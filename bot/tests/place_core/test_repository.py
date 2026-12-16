from collections import deque
import os
import uuid

import pytest

from hoja_place_core.models import DuplicateScope, ImportRequest, PlaceCandidate, PlaceType
from hoja_place_core.repository import GOOGLE_PROVIDER_CACHE_MAX_TTL_SECONDS, PlaceRepository
from hoja_place_core.urls import normalize_source_url


class ScriptedCursor:
    def __init__(self, rows=()):
        self.rows = deque(rows)
        self.executed = []
        self.rowcount = 1

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchone(self):
        return self.rows.popleft() if self.rows else None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class ScriptedConnection:
    def __init__(self, rows=()):
        self.cursor_instance = ScriptedCursor(rows)
        self.commit_count = 0
        self.rollback_count = 0

    def cursor(self, **_kwargs):
        return self.cursor_instance

    def commit(self):
        self.commit_count += 1

    def rollback(self):
        self.rollback_count += 1


def test_repository_queries_are_parameterized_and_source_lock_is_session_scoped():
    conn = ScriptedConnection([{"place_id": "p1", "place_type": "hotel"}])
    repository = PlaceRepository(conn)

    assert repository.find_source("instagram", "hash") == {"place_id": "p1", "place_type": "hotel"}
    repository.acquire_source_lock("instagram", "hash")
    repository.close_source_lock_savepoint()
    repository.release_source_lock("instagram", "hash")

    statements = conn.cursor_instance.executed
    assert statements[0][1] == ("instagram", "hash")
    assert "%s" in statements[0][0]
    assert statements[1] == ("SAVEPOINT hoja_place_source_lock", None)
    assert "pg_advisory_lock" in statements[2][0]
    assert statements[2][1] == ("instagram:hash",)
    assert statements[3] == ("RELEASE SAVEPOINT hoja_place_source_lock", None)
    assert "pg_advisory_unlock" in statements[4][0]
    assert statements[4][1] == ("instagram:hash",)


def test_new_place_keeps_original_social_identity_and_adds_provider_identity(monkeypatch):
    # Source recheck, provider-ID lookup, exact name/address lookup, original
    # source reselect, provider identity reselect, notebook-place lookup.
    monkeypatch.setattr("hoja_place_core.repository.uuid.uuid4", lambda: "generated")
    conn = ScriptedConnection([None, None, None, {"source_id": "ig-source", "place_id": "generated"}, {"source_id": "google-source", "place_id": "generated"}, None])
    repository = PlaceRepository(conn)
    request = ImportRequest("personal:U1", "U1", "https://instagram.com/reel/ABC/")
    source = normalize_source_url(request.source_url)
    candidate = PlaceCandidate(
        "Example Hotel", PlaceType.HOTEL, "1 Main Street", provider="google_maps",
        provider_place_id="google-place-1", fields={"rating": 4.8},
    )

    result = repository.resolve_and_link(request, source, candidate, api_calls=2)

    assert result.place_type is PlaceType.HOTEL
    insert_source_params = [
        params for sql, params in conn.cursor_instance.executed
        if "INSERT INTO hoja_place_sources" in sql
    ]
    assert len(insert_source_params) == 2
    original, provider_identity = insert_source_params
    assert original[2:7] == ("instagram", None, source.original_url, source.normalized_url, source.url_hash)
    assert provider_identity[2:] == ("google_maps", "google-place-1", candidate.google_maps_url or None, '{}')
    source_insert_sql = next(
        sql for sql, _ in conn.cursor_instance.executed
        if "INSERT INTO hoja_place_sources" in sql
    )
    assert "%s" in source_insert_sql
    assert source.original_url not in source_insert_sql
    assert all(isinstance(params[0], str) for sql, params in conn.cursor_instance.executed if "INSERT INTO hoja_places" in sql)


def test_private_and_ttl_provider_fields_never_enter_global_or_source_json(monkeypatch):
    monkeypatch.setattr("hoja_place_core.repository.uuid.uuid4", lambda: "generated")
    conn = ScriptedConnection([
        None, None, None,
        {"source_id": "ig-source", "place_id": "generated"},
        {"source_id": "google-source", "place_id": "generated"},
        None,
    ])
    repository = PlaceRepository(conn)
    request = ImportRequest("personal:U1", "U1", "https://instagram.com/reel/private/")
    candidate = PlaceCandidate(
        "Private Hotel",
        PlaceType.HOTEL,
        "1 Main Street",
        provider="google_maps",
        provider_place_id="google-private",
        fields={"safe_canonical": "value"},
        source_fields={"source_summary": "social post summary"},
        private_fields={"user_review": "U1 secret note"},
        provider_cache_fields={"google_review": "temporary provider summary"},
        provider_cache_ttl_seconds=86400,
    )

    repository.resolve_and_link(
        request, normalize_source_url(request.source_url), candidate, api_calls=1
    )

    place_params = next(
        params for sql, params in conn.cursor_instance.executed
        if "INSERT INTO hoja_places" in sql
    )
    assert place_params[-1] == '{"safe_canonical": "value"}'
    source_params = [
        params for sql, params in conn.cursor_instance.executed
        if "INSERT INTO hoja_place_sources" in sql
    ]
    assert source_params[0][-1] == '{"source_summary": "social post summary"}'
    assert source_params[1][-1] == '{}'
    assert "U1 secret note" not in str(place_params + tuple(source_params))
    assert "temporary provider summary" not in str(place_params + tuple(source_params))

    private_write = next(
        (sql, params) for sql, params in conn.cursor_instance.executed
        if "private_metadata_json" in sql and sql.lstrip().startswith("UPDATE")
    )
    assert private_write[1] == ('{"user_review": "U1 secret note"}', "generated")
    cache_write = next(
        (sql, params) for sql, params in conn.cursor_instance.executed
        if "INSERT INTO hoja_place_provider_cache" in sql
    )
    assert cache_write[1] == (
        "generated", "place_details", "google_maps",
        '{"google_review": "temporary provider summary"}', 86400,
    )
    assert "fetched_at" in cache_write[0]
    assert "expires_at" in cache_write[0]
    assert "payload_json = EXCLUDED.payload_json" in cache_write[0]
    assert "hoja_place_provider_cache.payload_json ||" not in cache_write[0]


def test_private_metadata_is_scoped_by_notebook_and_place():
    owner_conn = ScriptedConnection([{"private_metadata_json": {"user_review": "private"}}])
    other_conn = ScriptedConnection([None])

    assert PlaceRepository(owner_conn).get_private_metadata("personal:U1", "p1") == {
        "user_review": "private"
    }
    assert PlaceRepository(other_conn).get_private_metadata("personal:U2", "p1") == {}
    owner_sql, owner_params = owner_conn.cursor_instance.executed[0]
    other_sql, other_params = other_conn.cursor_instance.executed[0]
    assert "np.notebook_id = %s AND np.place_id = %s" in owner_sql
    assert owner_params == ("personal:U1", "p1")
    assert other_params == ("personal:U2", "p1")


@pytest.mark.parametrize(
    ("field_group", "payload"),
    [
        ("fields", {"user_review": "private"}),
        ("fields", {"nested": {"google_good_review": "provider"}}),
        ("fields", {"promo_summary": "unknown provenance"}),
        ("source_fields", {"google_bad_review": "provider"}),
        ("provider_cache_fields", {"nested": {"user_review": "private"}}),
        ("private_fields", {"user_review": {"google_review": "provider"}}),
    ],
)
def test_repository_rejects_forbidden_global_or_source_metadata(field_group, payload):
    conn = ScriptedConnection()
    request = ImportRequest("personal:U1", "U1", "https://instagram.com/reel/leak/")
    candidate_kwargs = {field_group: payload}

    with pytest.raises(ValueError, match="forbidden"):
        PlaceRepository(conn).resolve_and_link(
            request,
            normalize_source_url(request.source_url),
            PlaceCandidate("Cafe", PlaceType.RESTAURANT, "1 Main", **candidate_kwargs),
            0,
        )

    assert not any(
        "INSERT INTO hoja_places" in sql or "INSERT INTO hoja_place_sources" in sql
        for sql, _params in conn.cursor_instance.executed
    )


def test_fast_hit_metadata_merge_rejects_nested_private_provider_cache_leak():
    conn = ScriptedConnection([{"notebook_place_id": "np-1"}])
    candidate = PlaceCandidate(
        "Cafe",
        provider="google_maps",
        provider_cache_fields={"nested": {"你的評價": "private"}},
        provider_cache_ttl_seconds=60,
    )

    with pytest.raises(ValueError, match="forbidden"):
        PlaceRepository(conn).merge_candidate_metadata("personal:U1", "p1", candidate)

    assert conn.cursor_instance.executed == []


@pytest.mark.parametrize("ttl", [0, -1, GOOGLE_PROVIDER_CACHE_MAX_TTL_SECONDS + 1])
def test_provider_cache_ttl_outside_retention_bound_is_rejected(ttl):
    conn = ScriptedConnection()
    request = ImportRequest("personal:U1", "U1", "https://instagram.com/reel/ttl/")
    candidate = PlaceCandidate(
        "Cafe",
        provider="google_maps",
        provider_cache_fields={"google_review": "temporary"},
        provider_cache_ttl_seconds=ttl,
    )

    with pytest.raises(ValueError, match="TTL"):
        PlaceRepository(conn).resolve_and_link(
            request, normalize_source_url(request.source_url), candidate, 0
        )

    assert conn.cursor_instance.executed == []


def test_provider_cache_reads_only_unexpired_rows_and_purges_expired_rows():
    fresh_conn = ScriptedConnection([{"payload_json": {"google_review": "fresh"}}])
    expired_conn = ScriptedConnection([None])
    purge_conn = ScriptedConnection()

    assert PlaceRepository(fresh_conn).get_provider_cache(
        "p1", "place_details", "google_maps"
    ) == {"google_review": "fresh"}
    assert PlaceRepository(expired_conn).get_provider_cache(
        "p1", "place_details", "google_maps"
    ) is None
    assert PlaceRepository(purge_conn).purge_expired_provider_cache(limit=250) == 1

    read_sql, read_params = fresh_conn.cursor_instance.executed[0]
    assert "expires_at > NOW()" in read_sql
    assert read_params == ("p1", "place_details", "google_maps")
    purge_sql, purge_params = purge_conn.cursor_instance.executed[0]
    assert "DELETE FROM hoja_place_provider_cache" in purge_sql
    assert "expires_at <= NOW()" in purge_sql
    assert "LIMIT %s" in purge_sql
    assert purge_params == (250,)
    assert purge_conn.commit_count == 0


def test_existing_place_keeps_stored_type_and_exact_matching_requires_both_nonblank_values(monkeypatch):
    monkeypatch.setattr("hoja_place_core.repository.uuid.uuid4", lambda: "generated")
    conn = ScriptedConnection([None, {"place_id": "p1", "place_type": "restaurant"}, {"source_id": "source-1", "place_id": "p1"}, {"source_id": "provider-source", "place_id": "p1"}, None])
    repository = PlaceRepository(conn)
    request = ImportRequest("personal:U1", "U1", "https://instagram.com/reel/ABC/", requested_type=PlaceType.HOTEL)
    candidate = PlaceCandidate("Same Name", PlaceType.HOTEL, "Other Address", provider="google_maps", provider_place_id="known")

    result = repository.resolve_and_link(request, normalize_source_url(request.source_url), candidate, 1)

    assert result.place_id == "p1"
    assert result.place_type is PlaceType.RESTAURANT
    assert not any("INSERT INTO hoja_places" in sql for sql, _ in conn.cursor_instance.executed)

    blank_conn = ScriptedConnection([None, {"source_id": "source-1", "place_id": "generated"}, None])
    blank_candidate = PlaceCandidate("", PlaceType.RESTAURANT, "", fields={})
    PlaceRepository(blank_conn).resolve_and_link(request, normalize_source_url(request.source_url), blank_candidate, 0)
    deterministic_match_queries = [
        sql for sql, _ in blank_conn.cursor_instance.executed
        if "FROM hoja_places" in sql
        and "normalized_name" in sql
        and "normalized_address" in sql
        and "merged_into_place_id" in sql
    ]
    assert deterministic_match_queries == []


def test_new_requested_type_wins_and_same_name_at_a_different_address_is_not_merged(monkeypatch):
    monkeypatch.setattr("hoja_place_core.repository.uuid.uuid4", lambda: "generated")
    conn = ScriptedConnection([None, None, {"source_id": "source-1", "place_id": "generated"}, None])
    repository = PlaceRepository(conn)
    request = ImportRequest(
        "personal:U1", "U1", "https://instagram.com/reel/ABC/", requested_type=PlaceType.HOTEL
    )
    candidate = PlaceCandidate("Same Name", PlaceType.RESTAURANT, "Other Address")

    result = repository.resolve_and_link(request, normalize_source_url(request.source_url), candidate, 0)

    assert result.place_type is PlaceType.HOTEL
    assert result.duplicate_scope is DuplicateScope.NONE
    exact_queries = [
        params for sql, params in conn.cursor_instance.executed
        if "normalized_name = %s AND normalized_address = %s" in sql
    ]
    assert exact_queries == [("same name", "other address")]
    place_insert = next(params for sql, params in conn.cursor_instance.executed if "INSERT INTO hoja_places" in sql)
    assert place_insert[1] == "hotel"


def test_source_conflict_reselects_the_canonical_place_id(monkeypatch):
    monkeypatch.setattr("hoja_place_core.repository.uuid.uuid4", lambda: "losing-uuid")
    # The source unique index wins a concurrent race; its reselect must replace
    # the generated UUID before the notebook relation is inserted.
    conn = ScriptedConnection([
        None, None,
        {"source_id": "canonical-source", "place_id": "canonical-place"},
        {"place_type": "restaurant"},
        None,
    ])
    request = ImportRequest("personal:U1", "U1", "https://instagram.com/reel/ABC/")

    result = PlaceRepository(conn).resolve_and_link(
        request,
        normalize_source_url(request.source_url),
        PlaceCandidate("Cafe", PlaceType.HOTEL, "1 Main Street"),
        0,
    )

    assert result.place_id == "canonical-place"
    assert result.place_type is PlaceType.RESTAURANT
    notebook_insert = next(
        params for sql, params in conn.cursor_instance.executed
        if "INSERT INTO hoja_notebook_places" in sql
    )
    assert notebook_insert[2] == "canonical-place"
    assert any(
        "DELETE FROM hoja_places" in sql and params == ("losing-uuid",)
        for sql, params in conn.cursor_instance.executed
    )


def test_provider_identity_conflict_moves_original_source_then_deletes_losing_place(monkeypatch):
    monkeypatch.setattr("hoja_place_core.repository.uuid.uuid4", lambda: "losing-uuid")
    conn = ScriptedConnection([
        None, None, None,
        {"source_id": "original-source", "place_id": "losing-uuid"},
        {"source_id": "provider-source", "place_id": "canonical-place"},
        {"place_type": "restaurant"},
        None,
    ])
    request = ImportRequest("personal:U1", "U1", "https://instagram.com/reel/ABC/")
    candidate = PlaceCandidate(
        "Cafe", PlaceType.HOTEL, "1 Main Street", provider="google_maps", provider_place_id="google-1"
    )

    result = PlaceRepository(conn).resolve_and_link(
        request, normalize_source_url(request.source_url), candidate, 1
    )

    assert result.place_id == "canonical-place"
    assert any(
        "UPDATE hoja_place_sources SET place_id = %s" in sql
        and params == ("canonical-place", "original-source", "losing-uuid")
        for sql, params in conn.cursor_instance.executed
    )
    assert any(
        "DELETE FROM hoja_places" in sql and params == ("losing-uuid",)
        for sql, params in conn.cursor_instance.executed
    )


def test_provider_identity_race_reassigns_new_source_from_preexisting_exact_place_without_deleting_it(monkeypatch):
    monkeypatch.setattr("hoja_place_core.repository.uuid.uuid4", lambda: "generated")
    conn = ScriptedConnection([
        None, None,
        {"place_id": "exact-place", "place_type": "hotel"},
        {"source_id": "original-source", "place_id": "exact-place"},
        {"source_id": "provider-source", "place_id": "provider-place"},
        {"place_type": "restaurant"},
        None,
    ])
    request = ImportRequest("personal:U1", "U1", "https://instagram.com/reel/ABC/")
    candidate = PlaceCandidate(
        "Cafe", PlaceType.HOTEL, "1 Main Street", provider="google_maps", provider_place_id="google-1"
    )

    result = PlaceRepository(conn).resolve_and_link(
        request, normalize_source_url(request.source_url), candidate, 1
    )

    assert result.place_id == "provider-place"
    assert any(
        "UPDATE hoja_place_sources SET place_id = %s" in sql
        and params == ("provider-place", "original-source", "exact-place")
        for sql, params in conn.cursor_instance.executed
    )
    assert not any(
        "DELETE FROM hoja_places" in sql and params == ("exact-place",)
        for sql, params in conn.cursor_instance.executed
    )


class SourceConflictCursor(ScriptedCursor):
    def execute(self, sql, params=None):
        super().execute(sql, params)
        if "INSERT INTO hoja_notebook_place_sources" in sql:
            self.rowcount = 0


def test_atomic_known_source_link_reports_place_then_source_membership():
    conn = ScriptedConnection([{"notebook_place_id": "notebook-place"}])
    conn.cursor_instance = SourceConflictCursor(conn.cursor_instance.rows)
    repository = PlaceRepository(conn)

    scope = repository.link_known_source("personal:U1", "p1", "source-b", "U1")

    assert scope is DuplicateScope.NOTEBOOK_SOURCE

    place_only_conn = ScriptedConnection([{"notebook_place_id": "notebook-place"}])
    assert PlaceRepository(place_only_conn).link_known_source(
        "personal:U1", "p1", "source-b", "U1"
    ) is DuplicateScope.NOTEBOOK_PLACE


def test_notebook_has_source_queries_the_private_source_relation_not_just_place_membership():
    conn = ScriptedConnection([(1,)])

    assert PlaceRepository(conn).notebook_has_source("personal:U1", "source-b") is True
    sql, params = conn.cursor_instance.executed[0]
    assert "hoja_notebook_place_sources" in sql
    assert "ns.source_id = %s" in sql
    assert params == ("personal:U1", "source-b")


def test_new_source_for_a_place_already_in_this_notebook_is_notebook_place(monkeypatch):
    monkeypatch.setattr("hoja_place_core.repository.uuid.uuid4", lambda: "generated")
    conn = ScriptedConnection([
        None,
        {"place_id": "p1", "place_type": "restaurant"},
        {"source_id": "original-source", "place_id": "p1"},
        {"source_id": "provider-source", "place_id": "p1"},
        {"notebook_place_id": "existing-notebook-place"},
    ])
    request = ImportRequest("personal:U1", "U1", "https://instagram.com/reel/new-source/")
    candidate = PlaceCandidate("Cafe", PlaceType.HOTEL, "1 Main Street", provider="google_maps", provider_place_id="google-1")

    result = PlaceRepository(conn).resolve_and_link(request, normalize_source_url(request.source_url), candidate, 1)

    assert result.duplicate_scope.value == "notebook_place"
    linked_source_params = [
        params for sql, params in conn.cursor_instance.executed
        if "INSERT INTO hoja_notebook_place_sources" in sql
    ]
    assert linked_source_params == [
        ("existing-notebook-place", "original-source"),
        ("existing-notebook-place", "provider-source"),
    ]


@pytest.mark.parametrize(
    ("source_url", "provider", "provider_place_id"),
    [
        ("https://instagram.com/reel/another-url/", "instagram", "instagram-media-1"),
        ("https://maps.google.com/?cid=another-url", "google_maps", "google-1"),
    ],
)
def test_existing_same_provider_identity_accepts_another_url_as_a_distinct_source(
    monkeypatch, source_url, provider, provider_place_id
):
    monkeypatch.setattr("hoja_place_core.repository.uuid.uuid4", lambda: "generated")
    conn = ScriptedConnection([
        None,
        {"place_id": "p1", "place_type": "restaurant"},
        {"source_id": "new-google-url", "place_id": "p1"},
        {"source_id": "canonical-google-identity", "place_id": "p1"},
        None,
    ])
    request = ImportRequest("personal:U1", "U1", source_url)
    candidate = PlaceCandidate(
        "Cafe", PlaceType.HOTEL, "1 Main Street", provider=provider, provider_place_id=provider_place_id
    )

    result = PlaceRepository(conn).resolve_and_link(
        request, normalize_source_url(request.source_url), candidate, 1
    )

    assert result.duplicate_scope is DuplicateScope.GLOBAL_PLACE
    source_inserts = [
        params for sql, params in conn.cursor_instance.executed
        if "INSERT INTO hoja_place_sources" in sql
    ]
    assert source_inserts[0][2:7] == (
        provider, None, request.source_url,
        normalize_source_url(request.source_url).normalized_url,
        normalize_source_url(request.source_url).url_hash,
    )
    assert source_inserts[1][2:4] == (provider, provider_place_id)


def test_exact_nonblank_normalized_name_and_address_reuses_global_place(monkeypatch):
    monkeypatch.setattr("hoja_place_core.repository.uuid.uuid4", lambda: "generated")
    conn = ScriptedConnection([
        None,
        {"place_id": "p-exact", "place_type": "restaurant"},
        {"source_id": "new-source", "place_id": "p-exact"},
        None,
    ])
    request = ImportRequest("personal:U1", "U1", "https://instagram.com/reel/exact/")
    candidate = PlaceCandidate("  Cafe  Name ", PlaceType.HOTEL, "  1 Main Street  ")

    result = PlaceRepository(conn).resolve_and_link(
        request, normalize_source_url(request.source_url), candidate, 7
    )

    assert result.place_id == "p-exact"
    assert result.place_type is PlaceType.RESTAURANT
    assert result.duplicate_scope is DuplicateScope.GLOBAL_PLACE
    assert result.api_calls_made == 7
    assert not any("INSERT INTO hoja_places" in sql for sql, _ in conn.cursor_instance.executed)


class NotebookConflictCursor(ScriptedCursor):
    def execute(self, sql, params=None):
        super().execute(sql, params)
        if "INSERT INTO hoja_notebook_places" in sql:
            self.rowcount = 0


def test_notebook_insert_conflict_reselects_canonical_relation_without_finalizing_transaction():
    conn = ScriptedConnection([None, {"notebook_place_id": "canonical-notebook-place"}])
    conn.cursor_instance = NotebookConflictCursor(conn.cursor_instance.rows)
    repository = PlaceRepository(conn)

    assert repository.link_notebook_place("personal:U1", "p1", "U1") is False
    assert conn.commit_count == conn.rollback_count == 0
    assert conn.cursor_instance.executed[-1][1] == ("personal:U1", "p1")


@pytest.mark.skipif(
    not os.getenv("HOJA_TEST_DATABASE_URL"),
    reason="set HOJA_TEST_DATABASE_URL for guarded two-connection PostgreSQL coverage",
)
def test_postgres_uncommitted_source_stays_protected_by_session_lock_until_batch_cleanup():
    """Exercise the race with two real sessions, without touching a non-test DB."""
    import psycopg2

    conn_one = psycopg2.connect(os.environ["HOJA_TEST_DATABASE_URL"])
    conn_two = psycopg2.connect(os.environ["HOJA_TEST_DATABASE_URL"])
    place_id = str(uuid.uuid4())
    source_hash = f"test-hash-{uuid.uuid4()}"
    lock_key = f"instagram:{source_hash}"
    created_rows = False
    try:
        with conn_one.cursor() as cursor:
            cursor.execute("SELECT current_database(), to_regclass('public.hoja_places'), to_regclass('public.hoja_place_sources')")
            database_name, places_table, sources_table = cursor.fetchone()
        conn_one.rollback()
        if not (
            database_name.startswith("hoja_place_test_")
            and places_table
            and sources_table
        ):
            pytest.skip("requires migrated, dedicated hoja_place_test_* database")

        with conn_one.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(hashtext(%s))", (lock_key,))
            cursor.execute(
                """INSERT INTO hoja_places
                   (place_id, place_type, classification_status, display_name, normalized_name)
                   VALUES (%s, %s, %s, %s, %s)""",
                (place_id, "restaurant", "confirmed", "Batch Cafe", "batch cafe"),
            )
            cursor.execute(
                """INSERT INTO hoja_place_sources
                   (source_id, place_id, provider, normalized_source_url_hash)
                   VALUES (%s, %s, %s, %s)""",
                (str(uuid.uuid4()), place_id, "instagram", source_hash),
            )
        created_rows = True

        with conn_two.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (lock_key,))
            assert cursor.fetchone() == (False,)
            cursor.execute(
                "SELECT place_id FROM hoja_place_sources WHERE provider = %s AND normalized_source_url_hash = %s",
                ("instagram", source_hash),
            )
            assert cursor.fetchone() is None

        conn_one.commit()
        with conn_two.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (lock_key,))
            assert cursor.fetchone() == (False,)

        with conn_one.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(hashtext(%s))", (lock_key,))
        with conn_two.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (lock_key,))
            assert cursor.fetchone() == (True,)
            cursor.execute(
                "SELECT place_id FROM hoja_place_sources WHERE provider = %s AND normalized_source_url_hash = %s",
                ("instagram", source_hash),
            )
            assert cursor.fetchone() == (place_id,)
            cursor.execute("SELECT pg_advisory_unlock(hashtext(%s))", (lock_key,))
        conn_two.rollback()
    finally:
        conn_one.rollback()
        try:
            if created_rows:
                with conn_one.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(hashtext(%s))", (lock_key,))
                with conn_two.cursor() as cursor:
                    cursor.execute("DELETE FROM hoja_place_sources WHERE place_id = %s", (place_id,))
                    cursor.execute("DELETE FROM hoja_places WHERE place_id = %s", (place_id,))
                conn_two.commit()
        finally:
            conn_one.close()
            conn_two.close()
