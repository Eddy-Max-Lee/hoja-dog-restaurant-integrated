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

DIARY_SCOPES = ["diary:read", "diary:write", "group:share"]


class PlaceRepository(Protocol):
    def search(self, subject: str, query: str, limit: int,
               offset: int = 0) -> list[dict]: ...


class InMemoryPlaceRepository:
    """MOCK data for local tests only — not production diary data."""

    data_source = "mock"

    def __init__(self, places: Optional[list[dict]] = None):
        self.places = places if places is not None else [
            {"id": "mock-1", "name": "示範拉麵店", "area": "台北", "tags": ["拉麵"],
             "diary": "我的食記", "owner": "hoja:user:demo"},
            {"id": "mock-2", "name": "示範咖啡廳", "area": "台南", "tags": ["咖啡"],
             "diary": "TIPSSE美食街", "owner": "hoja:group:tipsse"},
        ]

    def search(self, subject: str, query: str, limit: int,
               offset: int = 0) -> list[dict]:
        q = query.strip().lower()
        hits = [p for p in self.places
                if not q or q in p["name"].lower() or q in p["area"].lower()
                or any(q in t.lower() for t in p["tags"])]
        offset = max(0, offset)
        return hits[offset: offset + max(1, min(limit, 51))]


def build_app(config: AuthConfig, store: SQLiteStore, authenticator,
              repository: PlaceRepository, diary_resource: str,
              cimd_fetcher=None):
    provider = HojaAuthorization(config, store, authenticator, cimd_fetcher)
    verifier = TokenVerifier(config, store, provider.key.public_key())
    metadata_url = config.issuer + "/.well-known/oauth-protected-resource" + \
        urlsplit(diary_resource).path.rstrip("/")

    def claims(ctx: Context) -> Optional[dict]:
        request = ctx.request_context.request
        auth = request.headers.get("authorization", "") if request else ""
        token = auth[7:] if auth.startswith("Bearer ") else ""
        return verifier.verify(token, diary_resource, "diary:read") if token else None

    mcp = FastMCP(
        "Hoja Diary",
        instructions="貪吃狗食記：查詢使用者授權範圍內的食記地點。",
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
                      ctx: Context = None) -> dict[str, Any]:
        """搜尋使用者有權限的食記地點。query 傳空字串代表全部。
        每次最多 50 筆;has_more 為 true 時,帶 next_offset 再查下一頁。"""
        c = claims(ctx)
        if not c:
            return {"error": "unauthorized"}
        limit = max(1, min(limit, 50))
        offset = max(0, offset)
        hits = repository.search(c["sub"], query, limit + 1, offset)
        has_more = len(hits) > limit
        return {"places": hits[:limit], "has_more": has_more,
                "next_offset": offset + limit if has_more else None,
                "data_source": getattr(repository, "data_source", "unknown")}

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
