"""Production PlaceRepository backed by the existing Hoja PostgreSQL diary.

Data model (shared with web/main.py and bot/src/hoja_place_core):

* ``hoja_notebooks`` is the notebook registry. Read access is the same rule
  web and recorder use (``ACCESS_PREDICATE`` in bot/src/notebook_access.py):
  own personal notebook, or member of a group notebook, and not hidden.
  A failing access query raises; it never widens access.
* Storage version 1 notebooks keep places in a per-notebook legacy review
  table named by ``source_table_name`` (shop_name/address/conclusion/...).
* Storage version 2 notebooks use the normalized ``hoja_notebook_places``
  join to ``hoja_places``; web only reads those when
  ``HOJA_PLACE_READ_CUTOVER_READY=true``, and this repository mirrors that
  gate so MCP never reads ahead of the web cutover.

The connection is injected as a factory so tests can use a fake DB-API
connection and production can pool. Nothing here reads secrets: the
entrypoint builds the factory from its own environment (see
``connect_from_env`` for the variable names web already uses).
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Callable, Optional
from urllib.parse import urlsplit

_TABLE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
_SUBJECT = re.compile(r"^hoja:user:([A-Za-z0-9_:\-]{1,128})$")

# Copy of notebook_access.ACCESS_PREDICATE (a test keeps the two identical).
ACCESS_PREDICATE = """(
 (n.notebook_type = 'personal' AND n.owner_user_id = %(user_id)s)
 OR (n.notebook_type = 'group' AND EXISTS (
   SELECT 1 FROM hoja_notebook_members m
   WHERE m.notebook_id = n.notebook_id AND m.line_user_id = %(user_id)s
 ))
) AND NOT EXISTS (
 SELECT 1 FROM hoja_notebook_hidden h
 WHERE h.notebook_id = n.notebook_id AND h.line_user_id = %(user_id)s
)"""

_LEGACY_COLUMNS = (
    "id", "shop_name", "address", "conclusion", "recomm_dish", "contact",
    "latitude", "longtitude", "post_url", "gmap_link",
)


def line_user_id_from_subject(subject: str) -> Optional[str]:
    match = _SUBJECT.fullmatch(str(subject or ""))
    return match.group(1) if match else None


# -- business status (closed-place filtering) -----------------------------
# Status lives in an overlay table keyed by normalized name+address, so it
# covers v1 legacy tables and v2 normalized places alike without altering
# every per-notebook table, and the same shop copied into several diaries
# shares one status. See migrations/001_place_business_status.sql. When the
# table does not exist yet (pre-migration deploy) every place is "unknown"
# and nothing is filtered out.
BUSINESS_STATUSES = ("open", "temporarily_closed", "permanently_closed",
                     "reported_closed", "unknown")
REPORTABLE_STATUSES = ("open", "temporarily_closed", "permanently_closed")
STATUS_STALE_AFTER_DAYS = 90
_SEARCH_SCAN_CAP = 500  # matches scanned before filtering/pagination

_STATUS_FIELDS = ("business_status", "status_source", "status_checked_at",
                  "evidence_url", "google_place_id", "successor_name",
                  "successor_address")

# Same DDL as migrations/001_place_business_status.sql; run lazily on the
# first report so a deploy that skipped the migration still works, while
# search never issues DDL (missing table = every place "unknown").
_STATUS_DDL = """
CREATE TABLE IF NOT EXISTS hoja_place_status (
    status_key TEXT PRIMARY KEY,
    display_name TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    business_status TEXT NOT NULL DEFAULT 'unknown'
        CHECK (business_status IN ('open','temporarily_closed',
               'permanently_closed','reported_closed','unknown')),
    status_source TEXT NOT NULL DEFAULT '',
    status_checked_at TIMESTAMPTZ,
    evidence_url TEXT NOT NULL DEFAULT '',
    google_place_id TEXT NOT NULL DEFAULT '',
    successor_name TEXT NOT NULL DEFAULT '',
    successor_address TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS hoja_place_status_reports (
    id BIGSERIAL PRIMARY KEY,
    status_key TEXT NOT NULL,
    reporter_subject TEXT NOT NULL,
    requested_status TEXT NOT NULL,
    resulting_status TEXT NOT NULL,
    evidence_url TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS hoja_place_status_reports_key_idx
    ON hoja_place_status_reports (status_key, created_at);
"""


def normalize_place_key(name: str, address: str) -> str:
    def norm(value: str) -> str:
        return re.sub(r"\s+", "", str(value or "")).lower()
    return f"{norm(name)}|{norm(address)}"


def default_status() -> dict:
    return {"business_status": "unknown", "status_source": "",
            "status_checked_at": None, "evidence_url": "",
            "google_place_id": "", "successor_name": "",
            "successor_address": ""}


def validate_evidence_url(url: str) -> str:
    """Return the cleaned URL or raise ValueError. http/https only."""
    url = str(url or "").strip()
    if not url:
        return ""
    if len(url) > 2048 or any(ord(c) < 32 for c in url):
        raise ValueError("evidence_url too long or contains control characters")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("evidence_url must be an http(s) URL")
    return url


def decide_resulting_status(current: str, requested: str, *, is_owner: bool,
                            confirm: bool, prior_reporters: set,
                            reporter: str) -> str:
    """Anti-false-report state machine for report_place_status.

    A single closure report only reaches ``reported_closed`` (flagged, not
    recommended, but not yet excluded). It becomes ``permanently_closed``
    when the owner of a personal diary containing the place confirms it, or
    when a second distinct reporter reports it with evidence. Reopening a
    confirmed-closed place likewise needs the owner; otherwise the report
    is audited but the status stands.
    """
    if requested == "permanently_closed":
        if current == "permanently_closed":
            return current
        if confirm and is_owner:
            return "permanently_closed"
        if current == "reported_closed" and prior_reporters - {reporter}:
            return "permanently_closed"
        return "reported_closed"
    if requested == "temporarily_closed":
        return current if current == "permanently_closed" else "temporarily_closed"
    if requested == "open":
        if current == "permanently_closed" and not (confirm and is_owner):
            return current
        return "open"
    raise ValueError(f"status must be one of {REPORTABLE_STATUSES}")


def split_closed(places: list[dict], include_closed: bool):
    """Partition enriched places into (visible, excluded_closed summaries)."""
    visible, excluded = [], []
    for place in places:
        if place.get("business_status") == "permanently_closed" and not include_closed:
            excluded.append({
                "name": place.get("name", ""),
                "address": place.get("address", ""),
                "business_status": "permanently_closed",
                "evidence_url": place.get("evidence_url", ""),
                "status_checked_at": place.get("status_checked_at"),
                "successor_name": place.get("successor_name", ""),
                "successor_address": place.get("successor_address", ""),
            })
        else:
            visible.append(place)
    # One summary per shop, even if it was copied into several diaries.
    seen, unique = set(), []
    for item in excluded:
        key = normalize_place_key(item["name"], item["address"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return visible, unique


def _rows(cursor) -> list[dict]:
    cols = [d[0] for d in cursor.description]
    out = []
    for row in cursor.fetchall():
        out.append(row if isinstance(row, dict) else dict(zip(cols, row)))
    return out


class PostgresPlaceRepository:
    """Read-only search over the notebooks the subject may access."""

    data_source = "postgres"

    def __init__(self, connect: Callable, *, cutover_ready: Optional[bool] = None):
        self._connect = connect
        self._cutover_ready = (
            os.getenv("HOJA_PLACE_READ_CUTOVER_READY", "false").strip().lower() == "true"
            if cutover_ready is None else cutover_ready
        )

    # -- queries ---------------------------------------------------------
    def _accessible_notebooks(self, conn, line_user_id: str) -> list[dict]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT n.notebook_id, n.notebook_name, n.notebook_type, "
                "n.owner_user_id, n.source_table_name, n.storage_version "
                "FROM hoja_notebooks n WHERE " + ACCESS_PREDICATE +
                " ORDER BY CASE WHEN n.notebook_type = 'personal' THEN 0 ELSE 1 END, "
                "n.notebook_name, n.notebook_id",
                {"user_id": line_user_id},
            )
            return _rows(cur)

    def _search_normalized(self, conn, notebook, pattern, limit):
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.place_id, p.display_name, p.formatted_address,
                       p.latitude, p.longitude, np.user_note, np.visit_status
                FROM hoja_notebook_places np
                JOIN hoja_places p ON p.place_id = np.place_id
                WHERE np.notebook_id = %s
                  AND p.merged_into_place_id IS NULL
                  AND (%s IS NULL OR p.display_name ILIKE %s
                       OR p.formatted_address ILIKE %s OR np.user_note ILIKE %s)
                ORDER BY COALESCE(np.sort_order, 2147483647), np.created_at, p.place_id
                LIMIT %s
                """,
                (notebook["notebook_id"], pattern, pattern, pattern, pattern, limit),
            )
            return [
                {
                    "id": str(r["place_id"]),
                    "name": r.get("display_name") or "",
                    "area": r.get("formatted_address") or "",
                    "address": r.get("formatted_address") or "",
                    "tags": [],
                    "diary": notebook.get("notebook_name") or "",
                    "notebook_id": notebook["notebook_id"],
                    "owner": f"hoja:notebook:{notebook['notebook_id']}",
                    "latitude": r.get("latitude"),
                    "longitude": r.get("longitude"),
                    "note": r.get("user_note") or "",
                    "visited": r.get("visit_status") == "visited",
                }
                for r in _rows(cur)
            ]

    def _search_legacy(self, conn, notebook, pattern, limit):
        table = str(notebook.get("source_table_name") or "")
        if not _TABLE_NAME.fullmatch(table):
            return []
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = %s",
                (table,),
            )
            available = {r["column_name"] for r in _rows(cur)}
        if "shop_name" not in available:
            return []
        columns = [c for c in _LEGACY_COLUMNS if c in available]
        searchable = [c for c in ("shop_name", "address", "conclusion", "recomm_dish")
                      if c in available]
        where, params = "", []
        if pattern and searchable:
            where = "WHERE (" + " OR ".join(f'"{c}" ILIKE %s' for c in searchable) + ")"
            params = [pattern] * len(searchable)
        select = ", ".join(f'"{c}"' for c in columns)
        order = '"id"' if "id" in available else "ctid"
        with conn.cursor() as cur:
            cur.execute(
                f'SELECT {select} FROM "{table}" {where} ORDER BY {order} LIMIT %s',
                (*params, limit),
            )
            rows = _rows(cur)
        return [
            {
                "id": str(r.get("id") or f"{notebook['notebook_id']}:{r.get('shop_name','')}"),
                "name": r.get("shop_name") or "",
                "area": r.get("address") or "",
                "address": r.get("address") or "",
                "tags": [r["recomm_dish"]] if r.get("recomm_dish") else [],
                "diary": notebook.get("notebook_name") or "",
                "notebook_id": notebook["notebook_id"],
                "owner": f"hoja:notebook:{notebook['notebook_id']}",
                "latitude": r.get("latitude"),
                "longitude": r.get("longtitude"),
                "note": r.get("conclusion") or "",
                "contact": r.get("contact") or "",
                "post_url": r.get("post_url") or "",
                "google_url": r.get("gmap_link") or "",
            }
            for r in rows
        ]

    # -- business status overlay ------------------------------------------
    def _load_statuses(self, conn, places: list[dict]) -> dict:
        """status_key -> status fields; {} when the overlay table is absent."""
        keys = sorted({normalize_place_key(p.get("name", ""), p.get("address", ""))
                       for p in places})
        if not keys:
            return {}
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status_key, business_status, status_source, "
                    "status_checked_at, evidence_url, google_place_id, "
                    "successor_name, successor_address "
                    "FROM hoja_place_status WHERE status_key = ANY(%s)",
                    (keys,),
                )
                rows = _rows(cur)
        except Exception:
            # Pre-migration deploy (or no permission): treat all as unknown
            # rather than failing search or filtering anything out.
            try:
                conn.rollback()
            except Exception:
                pass
            return {}
        out = {}
        for row in rows:
            status = default_status()
            for field in _STATUS_FIELDS:
                value = row.get(field)
                if field == "status_checked_at" and value is not None:
                    value = value.isoformat() if hasattr(value, "isoformat") else str(value)
                status[field] = value if value is not None else status[field]
            if status["business_status"] not in BUSINESS_STATUSES:
                status["business_status"] = "unknown"
            out[row["status_key"]] = status
        return out

    @staticmethod
    def _enrich(places: list[dict], statuses: dict) -> list[dict]:
        for place in places:
            key = normalize_place_key(place.get("name", ""), place.get("address", ""))
            place.update(statuses.get(key) or default_status())
        return places

    def _search_all(self, conn, notebooks, pattern, cap: int) -> list[dict]:
        results: list[dict] = []
        for notebook in notebooks:
            if len(results) >= cap:
                break
            remaining = cap - len(results)
            version = notebook.get("storage_version")
            if str(version) == "2" and self._cutover_ready:
                results += self._search_normalized(conn, notebook, pattern, remaining)
            elif str(version) == "2":
                # Mirror web: v2 reads stay off until cutover is ready,
                # and the legacy table is no longer authoritative.
                continue
            else:
                results += self._search_legacy(conn, notebook, pattern, remaining)
        return results

    # -- PlaceRepository interface ---------------------------------------
    def search_with_status(self, subject: str, query: str, limit: int,
                           offset: int = 0,
                           include_closed: bool = False) -> dict:
        line_user_id = line_user_id_from_subject(subject)
        empty = {"places": [], "excluded_closed": [],
                 "excluded_closed_count": 0, "has_more": False,
                 "next_offset": None, "scan_truncated": False}
        if not line_user_id:
            return empty
        limit = max(1, min(int(limit or 20), 50))
        offset = max(0, int(offset or 0))
        q = (query or "").strip()
        pattern = f"%{q}%" if q else None
        conn = self._connect()
        try:
            notebooks = self._accessible_notebooks(conn, line_user_id)
            scanned = self._search_all(conn, notebooks, pattern, _SEARCH_SCAN_CAP)
            self._enrich(scanned, self._load_statuses(conn, scanned))
        finally:
            conn.close()
        visible, excluded = split_closed(scanned, include_closed)
        page = visible[offset:offset + limit]
        has_more = len(visible) > offset + limit
        return {"places": page, "excluded_closed": excluded,
                "excluded_closed_count": len(excluded),
                "has_more": has_more,
                "next_offset": offset + limit if has_more else None,
                "scan_truncated": len(scanned) >= _SEARCH_SCAN_CAP}

    def search(self, subject: str, query: str, limit: int,
               offset: int = 0) -> list[dict]:
        # Back-compat list interface; permanently closed places are still
        # excluded (limit may be 51 for the caller's has_more probe).
        result = self.search_with_status(
            subject, query, min(int(limit or 20), 51), offset)
        places = result["places"]
        if int(limit or 20) > 50 and result["has_more"]:
            places = places + self.search_with_status(
                subject, query, 1, offset + 50)["places"]
        return places

    def report_place_status(self, subject: str, *, place_id: str, name: str,
                            address: str, status: str, evidence_url: str = "",
                            note: str = "", successor_name: str = "",
                            successor_address: str = "",
                            google_place_id: str = "",
                            confirm: bool = False) -> dict:
        line_user_id = line_user_id_from_subject(subject)
        if not line_user_id:
            return {"error": "unauthorized"}
        if status not in REPORTABLE_STATUSES:
            return {"error": f"status must be one of {REPORTABLE_STATUSES}"}
        try:
            evidence_url = validate_evidence_url(evidence_url)
        except ValueError as exc:
            return {"error": str(exc)}
        key = normalize_place_key(name, address)
        conn = self._connect()
        try:
            notebooks = self._accessible_notebooks(conn, line_user_id)
            # The reporter may only act on a place in a diary they can read;
            # matching is by normalized name+address (legacy ids repeat
            # across notebooks, so the id alone never identifies a shop).
            scanned = self._search_all(conn, notebooks, f"%{name.strip()}%",
                                       _SEARCH_SCAN_CAP)
            matches = [p for p in scanned
                       if normalize_place_key(p.get("name", ""),
                                              p.get("address", "")) == key]
            if not matches:
                return {"error": "place_not_found_or_no_access"}
            owner_ids = {nb["notebook_id"] for nb in notebooks
                         if nb.get("notebook_type") == "personal"
                         and nb.get("owner_user_id") == line_user_id}
            is_owner = any(p.get("notebook_id") in owner_ids for p in matches)
            with conn.cursor() as cur:
                cur.execute(_STATUS_DDL)
                cur.execute(
                    "SELECT business_status FROM hoja_place_status "
                    "WHERE status_key = %s", (key,))
                rows = _rows(cur)
                current = rows[0]["business_status"] if rows else "unknown"
                cur.execute(
                    "SELECT DISTINCT reporter_subject FROM "
                    "hoja_place_status_reports WHERE status_key = %s "
                    "AND requested_status = 'permanently_closed'", (key,))
                prior = {r["reporter_subject"] for r in _rows(cur)}
                resulting = decide_resulting_status(
                    current, status, is_owner=is_owner, confirm=confirm,
                    prior_reporters=prior, reporter=subject)
                now = datetime.now(timezone.utc)
                cur.execute(
                    "INSERT INTO hoja_place_status (status_key, display_name, "
                    "address, business_status, status_source, "
                    "status_checked_at, evidence_url, google_place_id, "
                    "successor_name, successor_address, updated_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (status_key) DO UPDATE SET "
                    "business_status = EXCLUDED.business_status, "
                    "status_source = EXCLUDED.status_source, "
                    "status_checked_at = EXCLUDED.status_checked_at, "
                    "evidence_url = CASE WHEN EXCLUDED.evidence_url <> '' "
                    "THEN EXCLUDED.evidence_url "
                    "ELSE hoja_place_status.evidence_url END, "
                    "google_place_id = CASE WHEN EXCLUDED.google_place_id <> '' "
                    "THEN EXCLUDED.google_place_id "
                    "ELSE hoja_place_status.google_place_id END, "
                    "successor_name = CASE WHEN EXCLUDED.successor_name <> '' "
                    "THEN EXCLUDED.successor_name "
                    "ELSE hoja_place_status.successor_name END, "
                    "successor_address = CASE WHEN EXCLUDED.successor_address <> '' "
                    "THEN EXCLUDED.successor_address "
                    "ELSE hoja_place_status.successor_address END, "
                    "updated_at = EXCLUDED.updated_at",
                    (key, name.strip(), address.strip(), resulting,
                     "mcp_report", now, evidence_url,
                     google_place_id.strip()[:255],
                     successor_name.strip()[:200],
                     successor_address.strip()[:500], now))
                cur.execute(
                    "INSERT INTO hoja_place_status_reports (status_key, "
                    "reporter_subject, requested_status, resulting_status, "
                    "evidence_url, note, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (key, subject, status, resulting, evidence_url,
                     note.strip()[:1000], now))
            conn.commit()
            return {"ok": True, "name": name.strip(), "address": address.strip(),
                    "requested_status": status, "business_status": resulting,
                    "confirmed": resulting == status}
        finally:
            conn.close()


def connect_from_env():
    """Build a psycopg2 connection factory from web's existing env names.

    Returns None when no database is configured (neither DATABASE_URL nor
    POSTGRES_PASSWORD), so the entrypoint can fall back to the labelled
    mock for local verification only.
    """
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url and not os.getenv("POSTGRES_PASSWORD"):
        return None
    import psycopg2  # local import: only needed in production

    if database_url:
        return lambda: psycopg2.connect(database_url)
    kwargs = {
        "dbname": os.getenv("POSTGRES_DB", "hoja"),
        "user": os.getenv("POSTGRES_USER", "postgres"),
        "password": os.getenv("POSTGRES_PASSWORD"),
        "host": os.getenv("POSTGRES_HOST", "127.0.0.1"),
        "port": os.getenv("POSTGRES_PORT", "5432"),
    }
    return lambda: psycopg2.connect(**kwargs)


def repository_from_env():
    """Postgres repository when DB env is set, else None (mock fallback)."""
    connect = connect_from_env()
    return PostgresPlaceRepository(connect) if connect else None
