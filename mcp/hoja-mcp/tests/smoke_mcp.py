"""Local MCP smoke: real Streamable HTTP client -> whoami/search_places.

Uses a throwaway signing key and the mock repository. No production data.
Run: python tests/smoke_mcp.py
"""
import asyncio
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from hoja_auth import AuthConfig, SQLiteStore
from hoja_mcp import DIARY_SCOPES, InMemoryPlaceRepository, build_app

ISSUER = "http://127.0.0.1:8791"
DIARY = ISSUER + "/diary/mcp"


async def authenticator(request):
    return "hoja:user:smoke"


async def main():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM,
                            serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    config = AuthConfig(issuer=ISSUER, resources={DIARY: DIARY_SCOPES},
                        signing_key_pem=pem)
    app, provider = build_app(config, SQLiteStore(), authenticator,
                              InMemoryPlaceRepository(), DIARY)
    token = provider._issue(
        {"client_id": "smoke", "resource": DIARY, "scopes": ["diary:read"],
         "subject": "hoja:user:smoke", "redirect_uri": "https://x.test/cb",
         "code_challenge": "x" * 43, "state": None},
        family="smoke").access_token
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8791,
                                           log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    import httpx
    http_client = httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"},
                                    trust_env=False)
    async with streamable_http_client(ISSUER + "/mcp", http_client=http_client) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = [t.name for t in (await session.list_tools()).tools]
            print("tools:", tools)
            assert "whoami" in tools and "search_places" in tools
            who = await session.call_tool("whoami", {})
            print("whoami:", who.structuredContent)
            assert who.structuredContent["subject"] == "hoja:user:smoke"
            found = await session.call_tool("search_places", {"query": "拉麵"})
            print("search_places:", found.structuredContent)
            assert found.structuredContent["places"]
    server.should_exit = True
    print("SMOKE_OK")


if __name__ == "__main__":
    asyncio.run(main())
