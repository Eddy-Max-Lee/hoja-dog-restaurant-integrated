from dataclasses import replace
from collections import deque
import threading

import pytest
from psycopg2 import DatabaseError

from hoja_place_core.models import DuplicateScope, ImportRequest, ImportResult, PlaceCandidate, PlaceType
from hoja_place_core.repository import PlaceRepository
from hoja_place_core.service import PlaceImportService
from hoja_place_core.urls import normalize_source_url


class FakeRepository:
    """In-memory contract double; the service tests exercise real orchestration."""

    def __init__(self):
        self.sources = {}
        self.notebook_places = set()
        self.resolve_result = None
        self.commit_count = 0
        self.rollback_count = 0
        self.lock_count = 0
        self.release_count = 0
        self.resolve_calls = []
        self.recheck_source = None
        self.linked_sources = []
        self.source_links = set()
        self.deferred_locks = []
        self.fail_commit = False
        self.metadata_merges = []

    def find_source(self, provider, url_hash):
        return self.sources.get((provider, url_hash))

    def notebook_has_place(self, notebook_id, place_id):
        return (notebook_id, place_id) in self.notebook_places

    def link_notebook_place(self, notebook_id, place_id, actor_user_id):
        before = (notebook_id, place_id) in self.notebook_places
        self.notebook_places.add((notebook_id, place_id))
        return not before

    def acquire_source_lock(self, provider, url_hash):
        self.lock_count += 1

    def release_source_lock(self, provider, url_hash):
        self.release_count += 1

    def resolve_and_link(self, request, source, candidate, api_calls):
        self.resolve_calls.append((request, source, candidate, api_calls))
        if self.resolve_result is not None:
            return self.resolve_result
        return ImportResult(
            "new-place", request.notebook_id, candidate.place_type, DuplicateScope.NONE,
            "linked", api_calls, tuple(sorted(candidate.fields)),
        )

    def link_source_to_notebook(self, notebook_id, place_id, source_id, actor_user_id):
        self.linked_sources.append((notebook_id, place_id, source_id, actor_user_id))
        self.source_links.add((notebook_id, source_id))

    def link_known_source(self, notebook_id, place_id, source_id, actor_user_id):
        source_already_linked = (notebook_id, source_id) in self.source_links
        place_already_linked = (notebook_id, place_id) in self.notebook_places
        self.notebook_places.add((notebook_id, place_id))
        self.source_links.add((notebook_id, source_id))
        self.linked_sources.append((notebook_id, place_id, source_id, actor_user_id))
        if source_already_linked:
            return DuplicateScope.NOTEBOOK_SOURCE
        if place_already_linked:
            return DuplicateScope.NOTEBOOK_PLACE
        return DuplicateScope.GLOBAL_SOURCE

    def merge_candidate_metadata(self, notebook_id, place_id, candidate):
        self.metadata_merges.append((notebook_id, place_id, candidate))

    def validate_candidate(self, candidate):
        return None

    def close_source_lock_savepoint(self):
        pass

    def recover_source_lock(self, provider, url_hash):
        pass

    def _defer_source_lock(self, provider, url_hash):
        self.deferred_locks.append((provider, url_hash))

    def _release_deferred_source_locks(self):
        for provider, url_hash in self.deferred_locks:
            self.release_source_lock(provider, url_hash)
        self.deferred_locks.clear()

    def commit(self):
        self.commit_count += 1
        if self.fail_commit:
            raise RuntimeError("commit failed")

    def rollback(self):
        self.rollback_count += 1


def _request(url="https://instagram.com/reel/ABC/?igsh=tracking", candidate=None):
    return ImportRequest("personal:U1", "U1", url, candidate)


def _candidate(**changes):
    candidate = PlaceCandidate(
        "The Hotel", PlaceType.HOTEL, "1 Main Street", provider="google_maps",
        provider_place_id="google-123", fields={"rating": 5},
    )
    return replace(candidate, **changes)


def _enricher(candidate, source):
    return candidate or _candidate(), 2


def test_global_source_hit_links_notebook_without_provider_call():
    repository = FakeRepository()
    source = normalize_source_url(_request().source_url)
    repository.sources[(source.provider, source.url_hash)] = {
        "source_id": "s1", "place_id": "p1", "place_type": "hotel"
    }
    calls = []

    result = PlaceImportService(repository, lambda *args: calls.append(args)).import_place(_request())

    assert result.duplicate_scope is DuplicateScope.GLOBAL_SOURCE
    assert result.place_id == "p1"
    assert result.api_calls_made == 0
    assert calls == []
    assert repository.commit_count == 1
    assert repository.linked_sources == [("personal:U1", "p1", "s1", "U1")]


def test_notebook_source_hit_skips_enrichment_and_keeps_existing_place_type():
    repository = FakeRepository()
    source = normalize_source_url(_request().source_url)
    repository.sources[(source.provider, source.url_hash)] = {
        "source_id": "s1", "place_id": "p1", "place_type": "restaurant"
    }
    repository.notebook_places.add(("personal:U1", "p1"))
    repository.source_links.add(("personal:U1", "s1"))

    result = PlaceImportService(repository, _enricher).import_place(_request(candidate=_candidate()))

    assert result.duplicate_scope is DuplicateScope.NOTEBOOK_SOURCE
    assert result.place_type is PlaceType.RESTAURANT
    assert result.api_calls_made == 0


def test_known_source_still_merges_private_metadata_without_provider_call():
    repository = FakeRepository()
    request = _request(candidate=_candidate(private_fields={"user_review": "private"}))
    source = normalize_source_url(request.source_url)
    repository.sources[(source.provider, source.url_hash)] = {
        "source_id": "s1", "place_id": "p1", "place_type": "hotel"
    }
    calls = []

    PlaceImportService(repository, lambda *args: calls.append(args)).import_place(request)

    assert calls == []
    assert repository.metadata_merges == [("personal:U1", "p1", request.candidate)]


def test_known_source_validates_candidate_before_writing_links():
    repository = FakeRepository()
    request = _request(
        candidate=_candidate(
            provider_cache_fields={"nested": {"user_review": "private"}},
            provider_cache_ttl_seconds=60,
        )
    )
    source = normalize_source_url(request.source_url)
    repository.sources[(source.provider, source.url_hash)] = {
        "source_id": "s1", "place_id": "p1", "place_type": "hotel"
    }
    repository.validate_candidate = lambda candidate: (_ for _ in ()).throw(
        ValueError("forbidden private metadata")
    )

    with pytest.raises(ValueError, match="forbidden"):
        PlaceImportService(repository, _enricher).import_place(request)

    assert repository.linked_sources == []
    assert repository.metadata_merges == []
    assert repository.rollback_count == 1


def test_known_source_for_a_notebook_place_but_not_its_source_is_notebook_place_then_source():
    repository = FakeRepository()
    source = normalize_source_url(_request().source_url)
    repository.sources[(source.provider, source.url_hash)] = {
        "source_id": "source-b", "place_id": "p1", "place_type": "restaurant"
    }
    repository.notebook_places.add(("personal:U1", "p1"))
    repository.source_links.add(("personal:U1", "source-a"))
    service = PlaceImportService(repository, _enricher)

    first = service.import_place(_request())
    second = service.import_place(_request())

    assert first.duplicate_scope is DuplicateScope.NOTEBOOK_PLACE
    assert second.duplicate_scope is DuplicateScope.NOTEBOOK_SOURCE


def test_unseen_source_is_locked_rechecked_then_enriched_and_lock_is_released():
    repository = FakeRepository()
    enriched = []

    result = PlaceImportService(repository, lambda candidate, source: (enriched.append(source) or _candidate(), 3)).import_place(_request())

    assert result.duplicate_scope is DuplicateScope.NONE
    assert repository.lock_count == repository.release_count == 1
    assert len(enriched) == 1
    assert repository.resolve_calls[0][1] == normalize_source_url(_request().source_url)
    assert result.api_calls_made == 3


def test_source_appearing_while_locked_returns_global_source_without_enrichment():
    repository = FakeRepository()
    request = _request()
    source = normalize_source_url(request.source_url)
    original_acquire = repository.acquire_source_lock

    def acquire_and_publish(provider, url_hash):
        original_acquire(provider, url_hash)
        repository.sources[(provider, url_hash)] = {
            "source_id": "s2", "place_id": "p2", "place_type": "attraction"
        }

    repository.acquire_source_lock = acquire_and_publish
    calls = []

    result = PlaceImportService(repository, lambda *args: calls.append(args)).import_place(request)

    assert result.duplicate_scope is DuplicateScope.GLOBAL_SOURCE
    assert result.place_id == "p2"
    assert result.api_calls_made == 0
    assert calls == []
    assert repository.release_count == 1


def test_lock_is_released_and_transaction_rolled_back_when_enrichment_fails():
    repository = FakeRepository()

    def fail(*_args):
        raise RuntimeError("provider unavailable")

    with pytest.raises(RuntimeError, match="provider unavailable"):
        PlaceImportService(repository, fail).import_place(_request())

    assert repository.lock_count == repository.release_count == 1
    assert repository.commit_count == 0
    assert repository.rollback_count == 1


def test_service_commits_once_and_direct_finalize_false_is_rejected():
    repository = FakeRepository()
    service = PlaceImportService(repository, _enricher)

    service.import_place(_request())
    with pytest.raises(ValueError, match="batch"):
        service.import_place(_request(url="https://instagram.com/reel/OTHER/"), finalize=False)

    assert repository.commit_count == 1
    assert repository.rollback_count == 0


def test_batch_context_commits_then_releases_session_lock_without_exposing_early_cleanup():
    repository = FakeRepository()
    service = PlaceImportService(repository, _enricher)

    with service.batch() as batch:
        batch.import_place(_request())
        assert repository.lock_count == 1
        assert repository.release_count == 0
        assert repository.deferred_locks

    assert repository.commit_count == 1
    assert repository.release_count == 1


def test_batch_rejects_imports_outside_its_context_manager():
    batch = PlaceImportService(FakeRepository(), _enricher).batch()

    with pytest.raises(RuntimeError, match="context managers"):
        batch.import_place(_request())


def test_nested_batch_is_rejected_without_altering_outer_transaction_or_locks():
    repository = FakeRepository()
    service = PlaceImportService(repository, _enricher)

    with service.batch() as outer:
        outer.import_place(_request())
        with pytest.raises(RuntimeError, match="already active"):
            with service.batch():
                pass
        assert repository.commit_count == repository.rollback_count == 0
        assert repository.lock_count == 1
        assert repository.release_count == 0

    assert repository.commit_count == 1
    assert repository.release_count == 1
    with service.batch():
        pass


def test_direct_import_is_rejected_while_owning_batch_is_active_but_batch_import_works():
    repository = FakeRepository()
    service = PlaceImportService(repository, _enricher)

    with service.batch() as batch:
        with pytest.raises(RuntimeError, match="active"):
            service.import_place(_request())
        result = batch.import_place(_request())

    assert result.duplicate_scope is DuplicateScope.NONE
    assert repository.commit_count == 1


def test_second_service_sharing_connection_cannot_bypass_active_batch_guard():
    owner_repository = FakeRepository()
    bypass_repository = FakeRepository()
    shared_connection = object()
    owner_repository.conn = shared_connection
    bypass_repository.conn = shared_connection
    owner = PlaceImportService(owner_repository, _enricher)
    bypass = PlaceImportService(bypass_repository, _enricher)

    with owner.batch() as batch:
        with pytest.raises(RuntimeError, match="active"):
            bypass.import_place(_request())
        with pytest.raises(RuntimeError, match="active"):
            with bypass.batch():
                pass
        batch.import_place(_request())

    result = bypass.import_place(_request())
    assert result.duplicate_scope is DuplicateScope.NONE


def test_concurrent_batch_entries_on_one_connection_allow_exactly_one_owner():
    shared_connection = object()
    repositories = [FakeRepository(), FakeRepository()]
    for repository in repositories:
        repository.conn = shared_connection
    services = [PlaceImportService(repository, _enricher) for repository in repositories]
    start = threading.Barrier(2)
    entered = threading.Event()
    rejected = threading.Event()
    release = threading.Event()
    outcomes = []

    def enter_batch(service):
        start.wait()
        try:
            with service.batch():
                entered.set()
                release.wait(timeout=2)
            outcomes.append("owned")
        except RuntimeError:
            outcomes.append("rejected")
            rejected.set()

    threads = [threading.Thread(target=enter_batch, args=(service,)) for service in services]
    for thread in threads:
        thread.start()
    assert entered.wait(timeout=2)
    assert rejected.wait(timeout=2)
    release.set()
    for thread in threads:
        thread.join(timeout=2)

    assert sorted(outcomes) == ["owned", "rejected"]


def test_direct_import_reservation_blocks_second_direct_import_on_shared_connection():
    shared_connection = object()
    owner_repository = FakeRepository()
    bypass_repository = FakeRepository()
    owner_repository.conn = shared_connection
    bypass_repository.conn = shared_connection
    enrichment_started = threading.Event()
    release_enrichment = threading.Event()
    owner_errors = []

    def blocking_enricher(candidate, _source):
        enrichment_started.set()
        assert release_enrichment.wait(timeout=2)
        return candidate or _candidate(), 1

    owner = PlaceImportService(owner_repository, blocking_enricher)
    bypass = PlaceImportService(bypass_repository, _enricher)

    def run_owner_import():
        try:
            owner.import_place(_request())
        except Exception as exc:  # pragma: no cover - asserted from the main thread
            owner_errors.append(exc)

    thread = threading.Thread(target=run_owner_import)
    thread.start()
    assert enrichment_started.wait(timeout=2)

    with pytest.raises(RuntimeError, match="active"):
        bypass.import_place(_request())

    release_enrichment.set()
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert owner_errors == []


def test_rollback_only_batch_is_a_safe_dry_run_and_clears_the_active_guard():
    repository = FakeRepository()
    service = PlaceImportService(repository, _enricher)

    with service.batch() as batch:
        batch.import_place(_request())
        batch.mark_rollback_only()

    assert repository.commit_count == 0
    assert repository.rollback_count == 1
    assert repository.release_count == 1
    with service.batch():
        pass


def test_batch_guard_clears_after_commit_failure_and_exit_misuse():
    repository = FakeRepository()
    repository.fail_commit = True
    service = PlaceImportService(repository, _enricher)

    with pytest.raises(RuntimeError, match="commit failed"):
        with service.batch():
            pass
    repository.fail_commit = False
    with service.batch():
        pass

    never_entered = service.batch()
    with pytest.raises(RuntimeError, match="never entered"):
        never_entered.__exit__(None, None, None)
    with service.batch():
        pass


class SourceLockHeld(RuntimeError):
    pass


class SharedBatchState:
    def __init__(self):
        self.locks = set()
        self.committed_sources = {}


class SharedBatchRepository(FakeRepository):
    def __init__(self, state):
        super().__init__()
        self.state = state
        self.pending_sources = {}

    def find_source(self, provider, url_hash):
        return self.state.committed_sources.get((provider, url_hash))

    def acquire_source_lock(self, provider, url_hash):
        key = (provider, url_hash)
        if key in self.state.locks:
            raise SourceLockHeld("source lock is still held by the uncommitted importer")
        self.state.locks.add(key)
        self.lock_count += 1

    def release_source_lock(self, provider, url_hash):
        self.state.locks.remove((provider, url_hash))
        self.release_count += 1

    def resolve_and_link(self, request, source, candidate, api_calls):
        self.pending_sources[(source.provider, source.url_hash)] = {
            "source_id": "source-1", "place_id": "p1", "place_type": candidate.place_type.value
        }
        return ImportResult(
            "p1", request.notebook_id, candidate.place_type, DuplicateScope.NONE,
            "linked", api_calls, (),
        )

    def commit(self):
        self.state.committed_sources.update(self.pending_sources)
        self.pending_sources.clear()
        super().commit()


def test_deferred_batch_lock_prevents_a_second_connection_from_reenriching_uncommitted_source():
    state = SharedBatchState()
    first_repository = SharedBatchRepository(state)
    second_repository = SharedBatchRepository(state)
    first_calls = []
    second_calls = []
    first_service = PlaceImportService(
        first_repository, lambda candidate, source: (first_calls.append(source) or _candidate(), 1)
    )
    second_service = PlaceImportService(
        second_repository, lambda candidate, source: (second_calls.append(source) or _candidate(), 1)
    )

    with first_service.batch() as batch:
        batch.import_place(_request())
        with pytest.raises(SourceLockHeld):
            second_service.import_place(_request())
        assert len(first_calls) == 1
        assert second_calls == []

    result = second_service.import_place(_request())

    assert result.duplicate_scope is DuplicateScope.GLOBAL_SOURCE
    assert second_calls == []


def test_batch_context_rolls_back_and_releases_locks_when_enrichment_fails():
    repository = FakeRepository()

    with pytest.raises(RuntimeError, match="broken"):
        with PlaceImportService(
            repository, lambda *_args: (_ for _ in ()).throw(RuntimeError("broken"))
        ).batch() as batch:
            batch.import_place(_request())

    assert repository.commit_count == 0
    assert repository.rollback_count == 1
    assert repository.release_count == 1


class AbortedTransactionCursor:
    def __init__(self, connection):
        self.connection = connection
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if "ROLLBACK TO SAVEPOINT" in sql:
            self.connection.aborted = False
            return
        if self.connection.aborted:
            raise DatabaseError("current transaction is aborted")
        if "pg_advisory_lock" in sql:
            self.connection.source_lock_held = True
        elif "pg_advisory_unlock" in sql:
            self.connection.source_lock_held = False
        elif "SELECT s.source_id" in sql and self.connection.source_lock_held:
            self.connection.aborted = True
            raise DatabaseError("synthetic write failure")

    def fetchone(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class AbortedTransactionConnection:
    def __init__(self):
        self.aborted = False
        self.source_lock_held = False
        self.cursor_instance = AbortedTransactionCursor(self)
        self.commit_count = 0
        self.rollback_count = 0

    def cursor(self, **_kwargs):
        return self.cursor_instance

    def commit(self):
        self.commit_count += 1

    def rollback(self):
        self.rollback_count += 1


def test_batch_sql_error_rolls_back_only_lock_savepoint_then_unlocks_and_preserves_error():
    conn = AbortedTransactionConnection()
    repository = PlaceRepository(conn)
    service = PlaceImportService(repository, _enricher)

    with pytest.raises(DatabaseError, match="synthetic write failure"):
        with service.batch() as batch:
            batch.import_place(_request())

    statements = [sql for sql, _ in conn.cursor_instance.executed]
    assert any("ROLLBACK TO SAVEPOINT hoja_place_source_lock" in sql for sql in statements)
    assert any("pg_advisory_unlock" in sql for sql in statements)
    assert conn.source_lock_held is False
    assert conn.aborted is False
    assert conn.commit_count == 0
    assert conn.rollback_count == 1


class SavepointLifecycleCursor:
    def __init__(self, connection, rows):
        self.connection = connection
        self.rows = deque(rows)
        self.rowcount = 1

    def execute(self, sql, _params=None):
        if sql == "SAVEPOINT hoja_place_source_lock":
            self.connection.savepoint_active = True
            self.connection.events.append("savepoint")
        elif sql == "RELEASE SAVEPOINT hoja_place_source_lock":
            if self.connection.committed:
                raise DatabaseError("savepoint disappeared at commit")
            self.connection.savepoint_active = False
            self.connection.events.append("release_savepoint")
        elif "pg_advisory_unlock" in sql:
            self.connection.events.append("unlock")

    def fetchone(self):
        return self.rows.popleft() if self.rows else None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class SavepointLifecycleConnection:
    def __init__(self, rows):
        self.committed = False
        self.savepoint_active = False
        self.events = []
        self.cursor_instance = SavepointLifecycleCursor(self, rows)

    def cursor(self, **_kwargs):
        return self.cursor_instance

    def commit(self):
        self.committed = True
        self.savepoint_active = False  # PostgreSQL destroys savepoints on COMMIT.
        self.events.append("commit")

    def rollback(self):
        raise AssertionError("successful import must not roll back")


def test_finalize_success_closes_savepoint_before_commit_and_unlocks_afterward(monkeypatch):
    monkeypatch.setattr("hoja_place_core.repository.uuid.uuid4", lambda: "generated")
    conn = SavepointLifecycleConnection([
        None, None, None, None, None,
        {"source_id": "original-source", "place_id": "generated"},
        {"source_id": "provider-source", "place_id": "generated"},
        None,
    ])

    result = PlaceImportService(PlaceRepository(conn), _enricher).import_place(_request())

    assert result.duplicate_scope is DuplicateScope.NONE
    assert conn.events.index("release_savepoint") < conn.events.index("commit")
    assert conn.events.index("commit") < conn.events.index("unlock")


@pytest.mark.parametrize(
    ("scope", "notebook_has_place"),
    [
        (DuplicateScope.NOTEBOOK_PLACE, True),
        (DuplicateScope.GLOBAL_PLACE, False),
        (DuplicateScope.NONE, False),
    ],
)
def test_resolve_outcomes_are_returned_unchanged(scope, notebook_has_place):
    repository = FakeRepository()
    repository.resolve_result = ImportResult(
        "p-existing", "personal:U1", PlaceType.RESTAURANT, scope, "linked", 1, ()
    )
    if notebook_has_place:
        repository.notebook_places.add(("personal:U1", "p-existing"))

    result = PlaceImportService(repository, _enricher).import_place(_request())

    assert result.duplicate_scope is scope


def test_place_key_keeps_a_second_place_from_the_same_post_off_the_first_source():
    repository = FakeRepository()
    post = "https://instagram.com/reel/ABC/"
    hotel_source = normalize_source_url(post, place_key="google-hotel")
    repository.sources[(hotel_source.provider, hotel_source.url_hash)] = {
        "source_id": "s-hotel", "place_id": "p-hotel", "place_type": "hotel"
    }
    bar = _candidate(display_name="The Bar", provider_place_id="google-bar")

    result = PlaceImportService(repository, _enricher).import_place(
        ImportRequest("personal:U1", "U1", post, bar, source_place_key="google-bar")
    )

    assert result.place_id == "new-place"
    assert repository.resolve_calls[0][1].url_hash != hotel_source.url_hash
