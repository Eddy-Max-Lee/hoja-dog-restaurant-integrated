"""Dedup-first orchestration for normalized place imports."""

import threading

from .models import DuplicateScope, ImportRequest, ImportResult, PlaceType
from .urls import normalize_source_url


_BATCH_OWNERS = {}
_BATCH_OWNERS_LOCK = threading.RLock()


def _batch_scope(repository):
    """Return the shared repository/connection object that owns transaction state."""
    return getattr(repository, "conn", repository)


def _current_batch_owner(repository):
    scope = _batch_scope(repository)
    key = id(scope)
    with _BATCH_OWNERS_LOCK:
        entry = _BATCH_OWNERS.get(key)
        if entry is None:
            return None
        if entry[0] is not scope:
            # Defensive id-reuse protection for a released connection object.
            _BATCH_OWNERS.pop(key, None)
            return None
        return entry[1]


def _reserve_batch_owner(repository, token):
    """Atomically reserve a repository/connection for one import transaction."""
    scope = _batch_scope(repository)
    key = id(scope)
    with _BATCH_OWNERS_LOCK:
        entry = _BATCH_OWNERS.get(key)
        if entry is not None and entry[0] is not scope:
            _BATCH_OWNERS.pop(key, None)
            entry = None
        if entry is not None:
            if entry[1] is token:
                return
            raise RuntimeError("a place import batch is already active for this repository/connection")
        _BATCH_OWNERS[key] = (scope, token)


def _release_batch_owner(repository, token):
    """Release only the exact token that owns this repository/connection."""
    scope = _batch_scope(repository)
    key = id(scope)
    with _BATCH_OWNERS_LOCK:
        entry = _BATCH_OWNERS.get(key)
        if entry is not None and entry[0] is scope and entry[1] is token:
            _BATCH_OWNERS.pop(key, None)


class PlaceImportBatch:
    """Transaction-owning batch import context with guaranteed lock cleanup.

    Use ``with service.batch() as batch`` and call ``batch.import_place()``.
    The context commits successful work, rolls back on an exception, and only
    then releases any session advisory locks retained for deduplication.
    """

    def __init__(self, service):
        self._service = service
        self._entered = False
        self._closed = False
        self._rollback_only = False

    def __enter__(self):
        if self._closed:
            raise RuntimeError("a place import batch cannot be reused")
        if self._entered:
            raise RuntimeError("a place import batch is already active")
        self._service._activate_batch(self)
        self._entered = True
        return self

    def import_place(self, request: ImportRequest) -> ImportResult:
        if not self._entered or self._closed:
            raise RuntimeError("place import batches must be used as context managers")
        return self._service._import_place(request, finalize=False, batch_token=self)

    def mark_rollback_only(self):
        """Request rollback on normal context exit, for safe dry-run batches."""
        if not self._entered or self._closed:
            raise RuntimeError("place import batches must be used as context managers")
        self._rollback_only = True

    def __exit__(self, exc_type, exc_value, traceback):
        if not self._entered:
            raise RuntimeError("place import batch was never entered")
        self._closed = True
        repository = self._service.repository
        try:
            if exc_type is not None or self._rollback_only:
                try:
                    repository.rollback()
                except Exception:
                    pass
                try:
                    repository._release_deferred_source_locks()
                except Exception:
                    pass
                return False
            try:
                repository.commit()
            except Exception:
                try:
                    repository.rollback()
                except Exception:
                    pass
                try:
                    repository._release_deferred_source_locks()
                except Exception:
                    pass
                raise
            repository._release_deferred_source_locks()
            return False
        finally:
            self._service._deactivate_batch(self)


class PlaceImportService:
    """Coordinate cheap identity checks before invoking a provider enricher."""

    def __init__(self, repository, enricher):
        self.repository = repository
        self.enricher = enricher

    def _activate_batch(self, batch):
        _reserve_batch_owner(self.repository, batch)

    def _deactivate_batch(self, batch):
        _release_batch_owner(self.repository, batch)

    def import_place(self, request: ImportRequest, finalize: bool = True) -> ImportResult:
        """Import and commit one source. Use :meth:`batch` for batch imports."""
        if not finalize:
            raise ValueError("finalize=False is unsafe; use service.batch() instead")
        token = object()
        _reserve_batch_owner(self.repository, token)
        try:
            return self._import_place(request, finalize=True, batch_token=token)
        finally:
            _release_batch_owner(self.repository, token)

    def batch(self) -> PlaceImportBatch:
        """Return a context manager that owns batch transaction finalization."""
        return PlaceImportBatch(self)

    def _import_place(self, request: ImportRequest, finalize: bool, batch_token=None) -> ImportResult:
        owner = _current_batch_owner(self.repository)
        if owner is not batch_token:
            raise RuntimeError("only the owning import token may use this repository/connection")
        source = normalize_source_url(request.source_url, request.source_place_key)
        lock_acquired = False
        lock_savepoint_active = False
        lock_deferred = False
        failed = False
        try:
            existing = self.repository.find_source(source.provider, source.url_hash)
            if existing:
                result = self._link_known_source(request, existing)
            else:
                self.repository.acquire_source_lock(source.provider, source.url_hash)
                lock_acquired = True
                lock_savepoint_active = True
                # A peer may have completed the import while this caller waited.
                existing = self.repository.find_source(source.provider, source.url_hash)
                if existing:
                    result = self._link_known_source(request, existing)
                else:
                    candidate, api_calls = self.enricher(request.candidate, source)
                    result = self.repository.resolve_and_link(request, source, candidate, api_calls)
            if lock_savepoint_active:
                # The advisory lock stays held; only the savepoint must be
                # closed before COMMIT destroys PostgreSQL savepoints.
                self.repository.close_source_lock_savepoint()
                lock_savepoint_active = False
            if finalize:
                self.repository.commit()
            elif lock_acquired:
                # A source row is still uncommitted and invisible to other
                # sessions.  Hold this session lock until the batch caller has
                # committed or rolled back by PlaceImportBatch.
                self.repository._defer_source_lock(source.provider, source.url_hash)
                lock_deferred = True
            return result
        except Exception:
            failed = True
            # A PostgreSQL statement error aborts the current transaction.  The
            # repository's recovery hook rolls back only its lock savepoint, so a
            # session advisory lock can still be released without taking over a
            # batch migrator's enclosing transaction.
            if lock_acquired and lock_savepoint_active:
                try:
                    self.repository.recover_source_lock(source.provider, source.url_hash)
                except Exception:
                    # Cleanup must never replace the provider/database error that
                    # tells the caller why its import failed.
                    pass
                lock_savepoint_active = False
            if finalize:
                try:
                    self.repository.rollback()
                except Exception:
                    pass
            raise
        finally:
            if lock_acquired and not lock_deferred:
                try:
                    self.repository.release_source_lock(source.provider, source.url_hash)
                except Exception:
                    if not failed:
                        raise

    def _link_known_source(self, request: ImportRequest, existing) -> ImportResult:
        place_id = str(existing["place_id"])
        place_type = PlaceType(existing["place_type"])
        candidate = request.candidate
        if candidate is not None:
            self.repository.validate_candidate(candidate)
        scope = self.repository.link_known_source(
            request.notebook_id, place_id, str(existing["source_id"]), request.actor_user_id
        )
        if candidate is not None and (
            candidate.private_fields or candidate.provider_cache_fields
        ):
            self.repository.merge_candidate_metadata(
                request.notebook_id, place_id, candidate
            )
        return ImportResult(
            place_id=place_id,
            notebook_id=request.notebook_id,
            place_type=place_type,
            duplicate_scope=scope,
            source_status="linked",
            api_calls_made=0,
            fields_updated=(),
        )
