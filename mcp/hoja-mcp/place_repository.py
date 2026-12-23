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
from typing import Callable, Optional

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

    # -- PlaceRepository interface ---------------------------------------
    def search(self, subject: str, query: str, limit: int,
               offset: int = 0) -> list[dict]:
        line_user_id = line_user_id_from_subject(subject)
        if not line_user_id:
            return []
        limit = max(1, min(int(limit or 20), 51))  # 50 + has_more probe
        offset = max(0, int(offset or 0))
        end = offset + limit
        q = (query or "").strip()
        pattern = f"%{q}%" if q else None
        conn = self._connect()
        try:
            results: list[dict] = []
            for notebook in self._accessible_notebooks(conn, line_user_id):
                if len(results) >= end:
                    break
                remaining = end - len(results)
                version = notebook.get("storage_version")
                if str(version) == "2" and self._cutover_ready:
                    results += self._search_normalized(conn, notebook, pattern, remaining)
                elif str(version) == "2":
                    # Mirror web: v2 reads stay off until cutover is ready,
                    # and the legacy table is no longer authoritative.
                    continue
                else:
                    results += self._search_legacy(conn, notebook, pattern, remaining)
            return results[offset:end]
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
