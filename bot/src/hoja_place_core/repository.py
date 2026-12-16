"""PostgreSQL persistence for the normalized, dedup-first place import flow."""

import json
import uuid
from collections.abc import Mapping

from psycopg2.extras import RealDictCursor

from .models import DuplicateScope, ImportResult, PlaceType


# This is an internal conservative retention ceiling, not a claim that every
# Google field may be cached for this long. Deployments must lower it if the
# applicable Google terms or field-specific policy require a shorter window.
GOOGLE_PROVIDER_CACHE_MAX_TTL_SECONDS = 30 * 24 * 60 * 60

_PRIVATE_METADATA_KEYS = {"user_review", "你的評價"}
_PRIVATE_METADATA_ALLOWED_KEYS = {"user_review"}
_PROVIDER_CACHE_KEYS = {
    "google_review",
    "google_good_review",
    "google_bad_review",
    "Google評價",
    "Google好評總結",
    "Google差評總結",
    "reviewSummary",
    "generativeSummary",
    "reviews",
    "google_gemini_summary",
    "google_gemini_summary_source",
    "google_gemini_disclosure",
    "google_super_bad_review",
    "google_super_bad_reason",
    "google_super_bad_category",
    "google_super_bad_score",
    "google_super_bad_count",
    "google_review_suspicion_score",
    "google_review_suspicion_level",
    "google_review_suspicion_reasons",
}
_GLOBAL_ONLY_FORBIDDEN_KEYS = {"promo_summary", "優惠活動"}


def _contains_key(value, forbidden_keys):
    if isinstance(value, Mapping):
        return any(
            key in forbidden_keys or _contains_key(item, forbidden_keys)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(_contains_key(item, forbidden_keys) for item in value)
    return False


def _validate_metadata_boundaries(candidate):
    global_forbidden = (
        _PRIVATE_METADATA_KEYS | _PROVIDER_CACHE_KEYS | _GLOBAL_ONLY_FORBIDDEN_KEYS
    )
    source_forbidden = _PRIVATE_METADATA_KEYS | _PROVIDER_CACHE_KEYS
    if _contains_key(candidate.fields, global_forbidden):
        raise ValueError("forbidden private/provider metadata in global candidate fields")
    if _contains_key(candidate.source_fields, source_forbidden):
        raise ValueError("forbidden private/provider metadata in source candidate fields")
    private_keys = set(candidate.private_fields)
    if not private_keys.issubset(_PRIVATE_METADATA_ALLOWED_KEYS):
        raise ValueError("forbidden key in notebook-private candidate fields")
    if _contains_key(
        candidate.private_fields,
        _PROVIDER_CACHE_KEYS | _GLOBAL_ONLY_FORBIDDEN_KEYS,
    ):
        raise ValueError("forbidden provider metadata in notebook-private fields")
    if _contains_key(candidate.provider_cache_fields, _PRIVATE_METADATA_KEYS):
        raise ValueError("forbidden private metadata in provider cache fields")
    if candidate.provider_cache_fields:
        if not candidate.provider.strip():
            raise ValueError("provider cache fields require a provider")
        ttl_seconds = int(candidate.provider_cache_ttl_seconds)
        if not 0 < ttl_seconds <= GOOGLE_PROVIDER_CACHE_MAX_TTL_SECONDS:
            raise ValueError(
                "provider cache TTL must be positive and no greater than "
                f"{GOOGLE_PROVIDER_CACHE_MAX_TTL_SECONDS} seconds"
            )


class PlaceRepository:
    """A repository deliberately leaves transaction finalization to its caller."""

    def __init__(self, conn):
        self.conn = conn
        self._deferred_source_locks = []

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    @staticmethod
    def validate_candidate(candidate):
        """Validate storage partitions without performing any database write."""
        _validate_metadata_boundaries(candidate)

    def acquire_source_lock(self, provider, url_hash):
        """Take a session lock held across enrichment, rather than an xact lock."""
        with self.conn.cursor() as cursor:
            # A savepoint lets finalize=False callers recover from a database
            # error without an outer rollback.  PostgreSQL otherwise rejects the
            # advisory unlock while the transaction is aborted.
            cursor.execute("SAVEPOINT hoja_place_source_lock")
            try:
                cursor.execute(
                    "SELECT pg_advisory_lock(hashtext(%s))", (f"{provider}:{url_hash}",)
                )
            except Exception:
                cursor.execute("ROLLBACK TO SAVEPOINT hoja_place_source_lock")
                cursor.execute("RELEASE SAVEPOINT hoja_place_source_lock")
                raise

    def release_source_lock(self, provider, url_hash):
        """Release the session lock after its transaction/savepoint is complete."""
        with self.conn.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_unlock(hashtext(%s))", (f"{provider}:{url_hash}",)
            )

    def _defer_source_lock(self, provider, url_hash):
        """Keep a successful batch-import lock until its transaction has ended."""
        self._deferred_source_locks.append((provider, url_hash))

    def _release_deferred_source_locks(self):
        """Release deferred locks after the batch caller commits or rolls back.

        This deliberately does not commit or roll back the connection.  Callers
        should invoke it from ``finally`` after finalizing their transaction.
        """
        pending = self._deferred_source_locks
        self._deferred_source_locks = []
        for index, (provider, url_hash) in enumerate(pending):
            try:
                self.release_source_lock(provider, url_hash)
            except Exception:
                self._deferred_source_locks.extend(pending[index:])
                raise

    def close_source_lock_savepoint(self):
        """Close the lock savepoint while it still belongs to this transaction."""
        with self.conn.cursor() as cursor:
            cursor.execute("RELEASE SAVEPOINT hoja_place_source_lock")

    def recover_source_lock(self, provider, url_hash):
        """Recover a failed import so its session advisory lock can be released.

        This is intentionally a savepoint rollback, not ``conn.rollback()``:
        batch callers retain ownership of their enclosing transaction when they
        requested ``finalize=False``.
        """
        with self.conn.cursor() as cursor:
            cursor.execute("ROLLBACK TO SAVEPOINT hoja_place_source_lock")
            cursor.execute("RELEASE SAVEPOINT hoja_place_source_lock")

    def find_source(self, provider, url_hash):
        with self.conn.cursor(cursor_factory=RealDictCursor) as cursor:
            return self._find_source(cursor, provider, url_hash)

    @staticmethod
    def _find_source(cursor, provider, url_hash):
        cursor.execute(
            """SELECT s.source_id, s.place_id, p.place_type
               FROM hoja_place_sources AS s
               JOIN hoja_places AS p ON p.place_id = s.place_id
               WHERE s.provider = %s AND s.normalized_source_url_hash = %s""",
            (provider, url_hash),
        )
        return cursor.fetchone()

    def notebook_has_place(self, notebook_id, place_id):
        with self.conn.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM hoja_notebook_places WHERE notebook_id = %s AND place_id = %s",
                (notebook_id, place_id),
            )
            return cursor.fetchone() is not None

    def notebook_has_source(self, notebook_id, source_id):
        with self.conn.cursor() as cursor:
            cursor.execute(
                """SELECT 1 FROM hoja_notebook_place_sources AS ns
                   JOIN hoja_notebook_places AS np
                     ON np.notebook_place_id = ns.notebook_place_id
                   WHERE np.notebook_id = %s AND ns.source_id = %s""",
                (notebook_id, source_id),
            )
            return cursor.fetchone() is not None

    def get_private_metadata(self, notebook_id, place_id):
        """Read metadata only through its owning notebook relationship."""
        with self.conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """SELECT np.private_metadata_json
                   FROM hoja_notebook_places AS np
                   WHERE np.notebook_id = %s AND np.place_id = %s""",
                (notebook_id, place_id),
            )
            row = cursor.fetchone()
            return dict(row["private_metadata_json"] or {}) if row else {}

    def merge_candidate_metadata(self, notebook_id, place_id, candidate):
        """Merge notebook-private and expiring provider data for a known place."""
        self.validate_candidate(candidate)
        with self.conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """SELECT notebook_place_id FROM hoja_notebook_places
                   WHERE notebook_id = %s AND place_id = %s""",
                (notebook_id, place_id),
            )
            row = cursor.fetchone()
            if not row:
                raise RuntimeError("known place is not linked to the target notebook")
            self._merge_private_metadata(
                cursor, str(row["notebook_place_id"]), candidate.private_fields
            )
            provider = candidate.provider.strip()
            self._upsert_provider_cache(cursor, place_id, provider, candidate)

    def get_provider_cache(self, place_id, cache_kind, provider):
        """Return provider content only while its retention window is active."""
        with self.conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """SELECT payload_json FROM hoja_place_provider_cache
                   WHERE place_id = %s AND cache_kind = %s AND provider = %s
                     AND expires_at > NOW()""",
                (place_id, cache_kind, provider),
            )
            row = cursor.fetchone()
            return dict(row["payload_json"] or {}) if row else None

    def purge_expired_provider_cache(self, limit=1000):
        """Delete one bounded batch without finalizing the transaction."""
        limit = int(limit)
        if limit <= 0:
            raise ValueError("provider cache purge limit must be positive")
        with self.conn.cursor() as cursor:
            cursor.execute(
                """WITH expired AS (
                       SELECT ctid FROM hoja_place_provider_cache
                       WHERE expires_at <= NOW()
                       ORDER BY expires_at
                       LIMIT %s
                   )
                   DELETE FROM hoja_place_provider_cache AS cache
                   USING expired
                   WHERE cache.ctid = expired.ctid""",
                (limit,),
            )
            return cursor.rowcount

    def link_notebook_place(self, notebook_id, place_id, actor_user_id):
        with self.conn.cursor(cursor_factory=RealDictCursor) as cursor:
            _, inserted = self._ensure_notebook_place(
                cursor, notebook_id, place_id, actor_user_id
            )
            return inserted

    def link_source_to_notebook(self, notebook_id, place_id, source_id, actor_user_id):
        """Ensure the notebook's private relation records a known global source."""
        with self.conn.cursor(cursor_factory=RealDictCursor) as cursor:
            notebook_place_id, _ = self._ensure_notebook_place(
                cursor, notebook_id, place_id, actor_user_id
            )
            return self._link_source(cursor, notebook_place_id, source_id)

    def link_known_source(self, notebook_id, place_id, source_id, actor_user_id):
        """Atomically classify a known source at source, not only place, scope."""
        with self.conn.cursor(cursor_factory=RealDictCursor) as cursor:
            return self._link_known_source_cursor(
                cursor, notebook_id, place_id, source_id, actor_user_id
            )

    @classmethod
    def _link_known_source_cursor(cls, cursor, notebook_id, place_id, source_id, actor_user_id):
        notebook_place_id, notebook_inserted = cls._ensure_notebook_place(
            cursor, notebook_id, place_id, actor_user_id
        )
        source_inserted = cls._link_source(cursor, notebook_place_id, source_id)
        if not source_inserted:
            return DuplicateScope.NOTEBOOK_SOURCE
        if not notebook_inserted:
            return DuplicateScope.NOTEBOOK_PLACE
        return DuplicateScope.GLOBAL_SOURCE

    @staticmethod
    def _ensure_notebook_place(cursor, notebook_id, place_id, actor_user_id):
        cursor.execute(
            """SELECT notebook_place_id FROM hoja_notebook_places
               WHERE notebook_id = %s AND place_id = %s""",
            (notebook_id, place_id),
        )
        row = cursor.fetchone()
        if row:
            return str(row["notebook_place_id"]), False
        notebook_place_id = str(uuid.uuid4())
        cursor.execute(
            """INSERT INTO hoja_notebook_places
               (notebook_place_id, notebook_id, place_id, added_by_user_id)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (notebook_id, place_id) DO NOTHING""",
            (notebook_place_id, notebook_id, place_id, actor_user_id),
        )
        inserted = cursor.rowcount == 1
        if inserted:
            return notebook_place_id, True
        cursor.execute(
            """SELECT notebook_place_id FROM hoja_notebook_places
               WHERE notebook_id = %s AND place_id = %s""",
            (notebook_id, place_id),
        )
        canonical = cursor.fetchone()
        if not canonical:  # defensive: FK/unique state must be observable after conflict
            raise RuntimeError("notebook place conflict did not yield a canonical relation")
        return str(canonical["notebook_place_id"]), False

    @staticmethod
    def _link_source(cursor, notebook_place_id, source_id):
        cursor.execute(
            """INSERT INTO hoja_notebook_place_sources(notebook_place_id, source_id)
               VALUES (%s, %s) ON CONFLICT DO NOTHING""",
            (notebook_place_id, source_id),
        )
        return cursor.rowcount == 1

    @staticmethod
    def _find_provider_identity(cursor, provider, provider_place_id):
        cursor.execute(
            """SELECT s.source_id, s.place_id, p.place_type
               FROM hoja_place_sources AS s
               JOIN hoja_places AS p ON p.place_id = s.place_id
               WHERE s.provider = %s AND s.provider_place_id = %s""",
            (provider, provider_place_id),
        )
        return cursor.fetchone()

    @staticmethod
    def _find_exact_place(cursor, normalized_name, normalized_address):
        cursor.execute(
            """SELECT place_id, place_type FROM hoja_places
               WHERE normalized_name = %s AND normalized_address = %s
                 AND merged_into_place_id IS NULL
               LIMIT 1""",
            (normalized_name, normalized_address),
        )
        return cursor.fetchone()

    @staticmethod
    def _lock(cursor, key):
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (key,))

    def resolve_and_link(self, request, source, candidate, api_calls):
        """Resolve an enriched candidate and link it without committing.

        The service holds the source *session* lock while this method runs. Extra
        transaction locks make provider-identity and deterministic-name races
        converge as well.
        """
        _validate_metadata_boundaries(candidate)
        normalized_name = " ".join(candidate.display_name.casefold().split())
        normalized_address = " ".join(candidate.address.casefold().split())
        provider = candidate.provider.strip() or source.provider
        provider_place_id = candidate.provider_place_id.strip() or None

        with self.conn.cursor(cursor_factory=RealDictCursor) as cursor:
            source_hit = self._find_source(cursor, source.provider, source.url_hash)
            if source_hit:
                return self._resolve_source_hit(cursor, request, source_hit)

            if provider_place_id:
                self._lock(cursor, f"provider:{provider}:{provider_place_id}")
                place_row = self._find_provider_identity(cursor, provider, provider_place_id)
            else:
                place_row = None
            if not place_row and normalized_name and normalized_address:
                self._lock(cursor, f"place:{normalized_name}:{normalized_address}")
                place_row = self._find_exact_place(cursor, normalized_name, normalized_address)

            created = place_row is None
            if created:
                place_id = str(uuid.uuid4())
                place_type = request.requested_type or candidate.place_type
                cursor.execute(
                    """INSERT INTO hoja_places
                       (place_id, place_type, classification_status, display_name,
                        normalized_name, formatted_address, normalized_address,
                        latitude, longitude, canonical_data_json)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)""",
                    (
                        place_id, place_type.value,
                        "confirmed" if place_type is not PlaceType.UNKNOWN else "pending",
                        candidate.display_name, normalized_name, candidate.address,
                        normalized_address, candidate.latitude, candidate.longitude,
                        json.dumps(dict(candidate.fields), ensure_ascii=False),
                    ),
                )
            else:
                place_id = str(place_row["place_id"])
                place_type = PlaceType(place_row["place_type"])

            original_source_id, canonical_place = self._insert_original_source(
                cursor, place_id, source, candidate.source_fields
            )
            if canonical_place != place_id:
                # The unique index is the final concurrency guard; always use its
                # reselected canonical place rather than the losing insert's UUID.
                if created:
                    cursor.execute("DELETE FROM hoja_places WHERE place_id = %s", (place_id,))
                place_id = canonical_place
                cursor.execute("SELECT place_type FROM hoja_places WHERE place_id = %s", (place_id,))
                canonical_row = cursor.fetchone()
                place_type = PlaceType(canonical_row["place_type"])
                created = False

            provider_source_id = None
            if provider_place_id:
                provider_source_id, provider_place = self._insert_provider_identity(
                    cursor, place_id, provider, provider_place_id, candidate
                )
                if provider_place != place_id:
                    # The original URL source was attached to the current place
                    # regardless of whether it was newly created or an exact
                    # pre-existing match. Keep that identity with the provider
                    # canonical place selected by the unique provider key.
                    cursor.execute(
                        """UPDATE hoja_place_sources SET place_id = %s
                           WHERE source_id = %s AND place_id = %s""",
                        (provider_place, original_source_id, place_id),
                    )
                    if created:
                        # The original URL source was moved above, so the losing
                        # UUID has no remaining references and can be removed.
                        cursor.execute("DELETE FROM hoja_places WHERE place_id = %s", (place_id,))
                    place_id = provider_place
                    cursor.execute("SELECT place_type FROM hoja_places WHERE place_id = %s", (place_id,))
                    canonical_row = cursor.fetchone()
                    place_type = PlaceType(canonical_row["place_type"])
                    created = False

            notebook_place_id, notebook_inserted = self._ensure_notebook_place(
                cursor, request.notebook_id, place_id, request.actor_user_id
            )
            self._merge_private_metadata(
                cursor, notebook_place_id, candidate.private_fields
            )
            self._upsert_provider_cache(cursor, place_id, provider, candidate)
            source_inserted = self._link_source(cursor, notebook_place_id, original_source_id)
            if provider_source_id:
                self._link_source(cursor, notebook_place_id, provider_source_id)

        scope = (
            DuplicateScope.NONE if created else
            DuplicateScope.NOTEBOOK_SOURCE if not source_inserted else
            DuplicateScope.NOTEBOOK_PLACE if not notebook_inserted else
            DuplicateScope.GLOBAL_PLACE
        )
        return ImportResult(
            place_id, request.notebook_id, place_type, scope, "linked", api_calls,
            tuple(sorted(candidate.fields.keys())) if created else (),
        )

    def _resolve_source_hit(self, cursor, request, source_hit):
        place_id = str(source_hit["place_id"])
        place_type = PlaceType(source_hit["place_type"])
        scope = self._link_known_source_cursor(
            cursor, request.notebook_id, place_id, str(source_hit["source_id"]), request.actor_user_id
        )
        return ImportResult(
            place_id, request.notebook_id, place_type, scope, "linked", 0, (),
        )

    def _insert_original_source(self, cursor, place_id, source, fields):
        cursor.execute(
            """INSERT INTO hoja_place_sources
               (source_id, place_id, provider, provider_place_id, original_url,
                normalized_url, normalized_source_url_hash, source_payload)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
               ON CONFLICT DO NOTHING""",
            (
                str(uuid.uuid4()), place_id, source.provider, None,
                source.original_url, source.normalized_url, source.url_hash,
                json.dumps(dict(fields), ensure_ascii=False),
            ),
        )
        row = self._find_source(cursor, source.provider, source.url_hash)
        if not row:
            raise RuntimeError("source insert did not yield a canonical source")
        return str(row["source_id"]), str(row["place_id"])

    def _insert_provider_identity(self, cursor, place_id, provider, provider_place_id, candidate):
        cursor.execute(
            """INSERT INTO hoja_place_sources
               (source_id, place_id, provider, provider_place_id, original_url,
                normalized_url, normalized_source_url_hash, source_payload)
               VALUES (%s, %s, %s, %s, %s, NULL, NULL, %s::jsonb)
               ON CONFLICT DO NOTHING""",
            (
                str(uuid.uuid4()), place_id, provider, provider_place_id,
                candidate.google_maps_url or None,
                json.dumps({}, ensure_ascii=False),
            ),
        )
        row = self._find_provider_identity(cursor, provider, provider_place_id)
        if not row:
            raise RuntimeError("provider identity insert did not yield a canonical source")
        return str(row["source_id"]), str(row["place_id"])

    @staticmethod
    def _merge_private_metadata(cursor, notebook_place_id, private_fields):
        payload = dict(private_fields)
        if not payload:
            return
        cursor.execute(
            """UPDATE hoja_notebook_places
               SET private_metadata_json =
                       COALESCE(private_metadata_json, '{}'::jsonb) || %s::jsonb,
                   updated_at = NOW()
               WHERE notebook_place_id = %s""",
            (json.dumps(payload, ensure_ascii=False), notebook_place_id),
        )

    @staticmethod
    def _upsert_provider_cache(cursor, place_id, provider, candidate):
        payload = dict(candidate.provider_cache_fields)
        if not payload:
            return
        ttl_seconds = int(candidate.provider_cache_ttl_seconds)
        cursor.execute(
            """INSERT INTO hoja_place_provider_cache
               (place_id, cache_kind, provider, payload_json, fetched_at, expires_at)
               VALUES (%s, %s, %s, %s::jsonb, NOW(),
                       NOW() + (%s * INTERVAL '1 second'))
               ON CONFLICT (place_id, cache_kind, provider) DO UPDATE
               SET payload_json = EXCLUDED.payload_json,
                   fetched_at = EXCLUDED.fetched_at,
                   expires_at = EXCLUDED.expires_at""",
            (
                place_id,
                "place_details",
                provider,
                json.dumps(payload, ensure_ascii=False),
                ttl_seconds,
            ),
        )
