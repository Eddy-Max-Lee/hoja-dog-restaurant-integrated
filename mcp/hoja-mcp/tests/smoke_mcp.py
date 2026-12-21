"""Local MCP smoke: real Streamable HTTP client -> whoami/search_places.

Uses a throwaway signing key and the mock repository. No production data.
Run: python tests/smoke_mcp.py
"""
import asyncio
import sys
import socket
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

async def authenticator(request):
    return "hoja:user:smoke"


async def main():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    issuer = f"http://127.0.0.1:{listener.getsockname()[1]}"
    diary = issuer + "/diary/mcp"
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM,
                            serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    config = AuthConfig(issuer=issuer, resources={diary: DIARY_SCOPES},
                        signing_key_pem=pem)
    app, provider = build_app(config, SQLiteStore(), authenticator,
                              InMemoryPlaceRepository(), diary)
    token = provider._issue(
        {"client_id": "smoke", "resource": diary, "scopes": ["diary:read"],
         "subject": "hoja:user:smoke", "redirect_uri": "https://x.test/cb",
         "code_challenge": "x" * 43, "state": None},
        family="smoke").access_token
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=listener.getsockname()[1],
                                           log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    import httpx
    http_client = httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"},
                                    trust_env=False)
    async with streamable_http_client(issuer + "/mcp", http_client=http_client) as (read, write, _):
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
    thread.join(timeout=5)
    listener.close()
    print("SMOKE_OK")


if __name__ == "__main__":
    asyncio.run(main())
