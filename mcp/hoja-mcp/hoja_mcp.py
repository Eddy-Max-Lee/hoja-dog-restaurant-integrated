"""Hoja diary MCP (read-only skeleton): whoami + search_places.

Data layer is an interface. InMemoryPlaceRepository below is a clearly
labelled mock for local verification only; production must inject a
repository backed by the existing PostgreSQL diary tables. Nothing here
touches production data or secrets.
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
    def search(self, subject: str, query: str, limit: int) -> list[dict]: ...


class InMemoryPlaceRepository:
    """MOCK data for local tests only — not production diary data."""

    def __init__(self, places: Optional[list[dict]] = None):
        self.places = places if places is not None else [
            {"id": "mock-1", "name": "示範拉麵店", "area": "台北", "tags": ["拉麵"],
             "diary": "我的食記", "owner": "hoja:user:demo"},
            {"id": "mock-2", "name": "示範咖啡廳", "area": "台南", "tags": ["咖啡"],
             "diary": "TIPSSE美食街", "owner": "hoja:group:tipsse"},
        ]

    def search(self, subject: str, query: str, limit: int) -> list[dict]:
        q = query.strip().lower()
        hits = [p for p in self.places
                if not q or q in p["name"].lower() or q in p["area"].lower()
                or any(q in t.lower() for t in p["tags"])]
        return hits[: max(1, min(limit, 50))]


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
    def search_places(query: str, limit: int = 20, ctx: Context = None) -> dict[str, Any]:
        c = claims(ctx)
        if not c:
            return {"error": "unauthorized"}
        return {"places": repository.search(c["sub"], query, limit)}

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


if __name__ == "__main__":
    raise SystemExit(
        "Skeleton entrypoint is intentionally not wired to production. "
        "Inject signing key, authenticator (web LINE/Google session) and a "
        "PostgreSQL-backed PlaceRepository in the deployment entrypoint. "
        f"Env seen: HOJA_MCP_ISSUER={'set' if os.getenv('HOJA_MCP_ISSUER') else 'unset'}"
    )
