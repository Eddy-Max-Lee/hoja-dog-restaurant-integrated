"""Hoja diary MCP (read-only): whoami + search_places.

Production injects PostgresPlaceRepository (place_repository.py), which
reads the existing Hoja PostgreSQL diary tables scoped to the authorized
subject. InMemoryPlaceRepository is a clearly labelled mock used only
when no database is configured; search results carry ``data_source`` so
mock data can never pass as real diary data.
"""
from __future__ import annotations

import os
from typing import Any, Optional, Protocol
from urllib.parse import urlsplit

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse

from hoja_auth import AuthConfig, HojaAuthorization, SQLiteStore, TokenVerifier, oauth_routes
from place_repository import (REPORTABLE_STATUSES, STATUS_STALE_AFTER_DAYS,
                              decide_resulting_status, default_status,
                              normalize_place_key, split_closed,
                              validate_evidence_url)

DIARY_SCOPES = ["diary:read", "diary:write", "group:share"]

# Presentation guidance returned with every search_places result, so any
# Muse connected to Hoja lists diary places the same way. Server-side
# filtering (permanently_closed excluded by default) is the guarantee;
# this block guides what the model shows and when it must verify.
PRESENTATION = {
    "list_fields": ["name（店名）", "address（地址）", "tags（招牌菜）",
                    "note（食記心得）", "post_url（原始貼文連結）"],
    "do_not_list": ["owner", "notebook_id", "id", "status_key"],
    "status_stale_after_days": STATUS_STALE_AFTER_DAYS,
    "rules": [
        "推薦前先看 business_status：permanently_closed 已由 server 預設排除，"
        "excluded_closed 裡的店要向使用者說明已歇業，並提供 successor 替代分店。",
        "temporarily_closed 或 reported_closed 的店不可推薦當下前往；"
        "可以提及並標明狀態。",
        "business_status=unknown，或 status_checked_at 為空/超過 "
        f"{STATUS_STALE_AFTER_DAYS} 天時，推薦前必須先查證該店目前是否仍在營業。",
        "查證到歇業（或恢復營業）時，呼叫 report_place_status 回報，"
        "附上證據連結 evidence_url；不要只在對話裡講完就算了。",
        "同一家店在多本食記重複出現時只列一次。",
    ],
}

SERVER_INSTRUCTIONS = (
    "貪吃狗食記：查詢使用者授權範圍內的食記地點。"
    "search_places 已預設排除永久歇業的店；列出結果時依回傳的 "
    "presentation 區塊：列店名、地址、招牌菜、食記心得與原始貼文連結，"
    "不要列 owner/notebook_id 等內部欄位。business_status=unknown 或狀態"
    "過舊時推薦前先查證營業狀態；查證到歇業就用 report_place_status 回報。"
)


class PlaceRepository(Protocol):
    def search(self, subject: str, query: str, limit: int,
               offset: int = 0) -> list[dict]: ...


class InMemoryPlaceRepository:
    """MOCK data for local tests only — not production diary data."""

    data_source = "mock"

    def __init__(self, places: Optional[list[dict]] = None):
        self.places = places if places is not None else [
            {"id": "mock-1", "name": "示範拉麵店", "area": "台北",
             "address": "台北", "tags": ["拉麵"],
             "diary": "我的食記", "owner": "hoja:user:demo"},
            {"id": "mock-2", "name": "示範咖啡廳", "area": "台南",
             "address": "台南", "tags": ["咖啡"],
             "diary": "TIPSSE美食街", "owner": "hoja:group:tipsse"},
        ]
        self._statuses: dict[str, dict] = {}
        self._reports: list[dict] = []

    def _hits(self, query: str) -> list[dict]:
        q = query.strip().lower()
        hits = []
        for place in self.places:
            if (not q or q in place["name"].lower()
                    or q in place.get("area", "").lower()
                    or q in place.get("address", "").lower()
                    or any(q in t.lower() for t in place.get("tags", []))):
                enriched = dict(place)
                key = normalize_place_key(place.get("name", ""),
                                          place.get("address", ""))
                enriched.update(self._statuses.get(key) or default_status())
                hits.append(enriched)
        return hits

    def search_with_status(self, subject: str, query: str, limit: int,
                           offset: int = 0,
                           include_closed: bool = False) -> dict:
        limit = max(1, min(int(limit or 20), 50))
        offset = max(0, int(offset or 0))
        visible, excluded = split_closed(self._hits(query), include_closed)
        has_more = len(visible) > offset + limit
        return {"places": visible[offset:offset + limit],
                "excluded_closed": excluded,
                "excluded_closed_count": len(excluded),
                "has_more": has_more,
                "next_offset": offset + limit if has_more else None,
                "scan_truncated": False}

    def search(self, subject: str, query: str, limit: int,
               offset: int = 0) -> list[dict]:
        result = self.search_with_status(subject, query,
                                         min(int(limit or 20), 51), offset)
        return result["places"]

    def report_place_status(self, subject: str, *, place_id: str, name: str,
                            address: str, status: str, evidence_url: str = "",
                            note: str = "", successor_name: str = "",
                            successor_address: str = "",
                            google_place_id: str = "",
                            confirm: bool = False) -> dict:
        if status not in REPORTABLE_STATUSES:
            return {"error": f"status must be one of {REPORTABLE_STATUSES}"}
        try:
            evidence_url = validate_evidence_url(evidence_url)
        except ValueError as exc:
            return {"error": str(exc)}
        key = normalize_place_key(name, address)
        matches = [p for p in self.places
                   if normalize_place_key(p.get("name", ""),
                                          p.get("address", "")) == key]
        if not matches:
            return {"error": "place_not_found_or_no_access"}
        is_owner = any(p.get("owner") == subject for p in matches)
        current = (self._statuses.get(key) or default_status())["business_status"]
        prior = {r["reporter"] for r in self._reports
                 if r["key"] == key and r["requested"] == "permanently_closed"}
        resulting = decide_resulting_status(
            current, status, is_owner=is_owner, confirm=confirm,
            prior_reporters=prior, reporter=subject)
        entry = dict(self._statuses.get(key) or default_status())
        entry.update({"business_status": resulting,
                      "status_source": "mcp_report",
                      "evidence_url": evidence_url or entry["evidence_url"],
                      "google_place_id": google_place_id or entry["google_place_id"],
                      "successor_name": successor_name or entry["successor_name"],
                      "successor_address": successor_address or entry["successor_address"]})
        self._statuses[key] = entry
        self._reports.append({"key": key, "reporter": subject,
                              "requested": status, "resulting": resulting,
                              "evidence_url": evidence_url, "note": note})
        return {"ok": True, "name": name, "address": address,
                "requested_status": status, "business_status": resulting,
                "confirmed": resulting == status}


def build_app(config: AuthConfig, store: SQLiteStore, authenticator,
              repository: PlaceRepository, diary_resource: str,
              cimd_fetcher=None):
    provider = HojaAuthorization(config, store, authenticator, cimd_fetcher)
    verifier = TokenVerifier(config, store, provider.key.public_key())
    metadata_url = config.issuer + "/.well-known/oauth-protected-resource" + \
        urlsplit(diary_resource).path.rstrip("/")

    def claims(ctx: Context, scope: str = "diary:read") -> Optional[dict]:
        request = ctx.request_context.request
        auth = request.headers.get("authorization", "") if request else ""
        token = auth[7:] if auth.startswith("Bearer ") else ""
        return verifier.verify(token, diary_resource, scope) if token else None

    mcp = FastMCP(
        "Hoja Diary",
        instructions=SERVER_INSTRUCTIONS,
        stateless_http=True, json_response=True,
    )

    @mcp.tool(structured_output=True,
              annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def whoami(ctx: Context) -> dict[str, Any]:
        c = claims(ctx)
        if not c:
            return {"error": "unauthorized"}
        return {"subject": c["sub"], "scopes": c.get("scope", "").split(),
                "client_id": c.get("client_id")}

    @mcp.tool(structured_output=True,
              annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def search_places(query: str, limit: int = 20, offset: int = 0,
                      include_closed: bool = False,
                      ctx: Context = None) -> dict[str, Any]:
        """搜尋使用者有權限的食記地點。query 傳空字串代表全部。
        每次最多 50 筆;has_more 為 true 時,帶 next_offset 再查下一頁。

        已永久歇業的店預設由 server 排除(include_closed=true 才列出),
        被排除的店在 excluded_closed 附歇業證據與替代分店,請向使用者
        說明。列出結果時依回傳的 presentation 區塊:列店名、地址、招牌菜
        (tags)、食記心得(note)、原始貼文連結(post_url),不要列
        owner/notebook_id 等內部欄位。business_status=unknown 或
        status_checked_at 過舊時,推薦前必須先查證是否仍在營業;
        temporarily_closed/reported_closed 不可推薦當下前往。查證到歇業
        時呼叫 report_place_status 回報並附證據連結。"""
        c = claims(ctx)
        if not c:
            return {"error": "unauthorized"}
        limit = max(1, min(limit, 50))
        offset = max(0, offset)
        if hasattr(repository, "search_with_status"):
            result = repository.search_with_status(
                c["sub"], query, limit, offset, include_closed)
        else:  # injected legacy repository: status unknown, nothing filtered
            hits = repository.search(c["sub"], query, limit + 1, offset)
            for hit in hits:
                hit.update(default_status())
            result = {"places": hits[:limit], "excluded_closed": [],
                      "excluded_closed_count": 0,
                      "has_more": len(hits) > limit,
                      "next_offset": offset + limit if len(hits) > limit else None,
                      "scan_truncated": False}
        result["presentation"] = PRESENTATION
        result["data_source"] = getattr(repository, "data_source", "unknown")
        return result

    @mcp.tool(structured_output=True,
              annotations=ToolAnnotations(readOnlyHint=False, openWorldHint=False))
    def report_place_status(place_id: str, name: str, address: str,
                            status: str, evidence_url: str = "",
                            note: str = "", successor_name: str = "",
                            successor_address: str = "",
                            google_place_id: str = "", confirm: bool = False,
                            ctx: Context = None) -> dict[str, Any]:
        """回報食記地點的營業狀態變更(需 diary:write)。
        status: permanently_closed / temporarily_closed / open。
        name 與 address 用 search_places 回傳的值。查證到歇業時附
        evidence_url(官方公告或新聞連結)與替代分店 successor_*。
        防誤報:單一歇業回報只進 reported_closed 待確認;食記擁有者以
        confirm=true 確認、或第二位不同使用者回報後,才正式標為
        permanently_closed 並由 search_places 預設排除。"""
        c = claims(ctx, "diary:write")
        if not c:
            return {"error": "unauthorized: diary:write scope required"}
        if status not in REPORTABLE_STATUSES:
            return {"error": f"status must be one of {REPORTABLE_STATUSES}"}
        if len(name) > 200 or len(address) > 500 or len(note) > 1000:
            return {"error": "field too long"}
        try:
            evidence_url = validate_evidence_url(evidence_url)
        except ValueError as exc:
            return {"error": str(exc)}
        if not hasattr(repository, "report_place_status"):
            return {"error": "repository does not support status reports"}
        return repository.report_place_status(
            c["sub"], place_id=place_id, name=name, address=address,
            status=status, evidence_url=evidence_url, note=note,
            successor_name=successor_name, successor_address=successor_address,
            google_place_id=google_place_id, confirm=confirm)

    app = mcp.streamable_http_app()
    app.router.routes.extend(oauth_routes(provider))

    class AuthGate:
        """401 + resource_metadata challenge for unauthenticated MCP calls."""

        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            if scope["type"] == "http" and scope["path"].rstrip("/") in ("/mcp", "/diary/mcp"):
                headers = dict(scope["headers"])
                auth = headers.get(b"authorization", b"").decode("latin1")
                token = auth[7:] if auth.startswith("Bearer ") else ""
                if not token or not verifier.verify(token, diary_resource, "diary:read"):
                    challenge = (f'Bearer resource_metadata="{metadata_url}", '
                                 'scope="diary:read"')
                    return await JSONResponse(
                        {"error": "unauthorized"}, status_code=401,
                        headers={"WWW-Authenticate": challenge})(scope, receive, send)
            return await self.inner(scope, receive, send)

    return AuthGate(app), provider


def build_repository_from_env():
    """Postgres repository when DB env is configured, else labelled mock.

    Entrypoint example::

        repository = build_repository_from_env()
        app, provider = build_app(config, store, authenticator,
                                  repository, diary_resource)

    DB env names match web/main.py: DATABASE_URL, or POSTGRES_DB /
    POSTGRES_USER / POSTGRES_PASSWORD / POSTGRES_HOST / POSTGRES_PORT.
    """
    from place_repository import repository_from_env

    repository = repository_from_env()
    if repository is None:
        print("WARNING: no diary database configured; "
              "search_places serves MOCK data (data_source=mock)", flush=True)
        return InMemoryPlaceRepository()
    return repository


if __name__ == "__main__":
    raise SystemExit(
        "Skeleton entrypoint is intentionally not wired to production. "
        "Inject signing key, authenticator (web LINE/Google session) and a "
        "PostgreSQL-backed PlaceRepository in the deployment entrypoint. "
        f"Env seen: HOJA_MCP_ISSUER={'set' if os.getenv('HOJA_MCP_ISSUER') else 'unset'}"
    )
