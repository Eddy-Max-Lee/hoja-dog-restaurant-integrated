import asyncio
import base64
import hashlib
import secrets
import re
import tempfile
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from hoja_auth import (CHATGPT_CALLBACK, CHATGPT_CLIENT_ID, AuthConfig,
                       ClientRecord, HojaAuthorization, SQLiteStore,
                       TokenVerifier, oauth_routes)
from hoja_mcp import DIARY_SCOPES, InMemoryPlaceRepository, build_app
from starlette.applications import Starlette

ISSUER = "https://hoja.test"
DIARY = ISSUER + "/diary/mcp"
FOODCALL = "https://foodcall.test/mcp"


def make_key():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(serialization.Encoding.PEM,
                             serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


async def authenticator(request):
    return request.headers.get("x-test-subject", "hoja:user:demo")


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class HojaAuthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = SQLiteStore()
        self.config = AuthConfig(
            issuer=ISSUER,
            resources={DIARY: DIARY_SCOPES, FOODCALL: ["foodcall"]},
            signing_key_pem=make_key(),
        )
        # Existing ChatGPT client: pre-registered, FoodCall resource only.
        self.store.put_client(ClientRecord(
            client_id=CHATGPT_CLIENT_ID, redirect_uris=[CHATGPT_CALLBACK],
            scopes=["foodcall"], resources=[FOODCALL], name="ChatGPT"))
        app, self.provider = build_app(self.config, self.store, authenticator,
                                       InMemoryPlaceRepository(), DIARY)
        self.transport = httpx.ASGITransport(app=app)

    def client(self):
        return httpx.AsyncClient(transport=self.transport, base_url=ISSUER,
                                 follow_redirects=False)

    async def register(self, c):
        r = await c.post("/oauth/register", json={
            "client_name": "Muse (test)",
            "redirect_uris": ["https://claude.test/callback"],
            "scope": "diary:read diary:write"})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["client_id"]

    async def authorize(self, c, client_id, redirect, resource, scope,
                        subject="hoja:user:demo"):
        verifier, challenge = pkce()
        r = await c.get("/oauth/authorize", params={
            "response_type": "code", "client_id": client_id,
            "redirect_uri": redirect, "code_challenge": challenge,
            "code_challenge_method": "S256", "resource": resource,
            "scope": scope, "state": "xyz"},
            headers={"x-test-subject": subject})
        self.assertEqual(r.status_code, 302, r.text)
        consent = r.headers["location"]
        r = await c.get(consent, headers={"x-test-subject": subject})
        self.assertEqual(r.status_code, 200, r.text)
        ident = parse_qs(urlsplit(consent).query)["request"][0]
        r = await c.post("/oauth/consent",
                         data={"request": ident, "decision": "allow"},
                         headers={"origin": ISSUER, "x-test-subject": subject})
        self.assertEqual(r.status_code, 303, r.text)
        qs = parse_qs(urlsplit(r.headers["location"]).query)
        self.assertEqual(qs["state"], ["xyz"])
        return qs["code"][0], verifier

    async def exchange(self, c, client_id, redirect, code, verifier, resource):
        return await c.post("/oauth/token", data={
            "grant_type": "authorization_code", "code": code,
            "redirect_uri": redirect, "client_id": client_id,
            "code_verifier": verifier, "resource": resource})

    async def test_discovery(self):
        async with self.client() as c:
            r = await c.get("/.well-known/oauth-authorization-server")
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertIn("registration_endpoint", body)
            self.assertIn("refresh_token", body["grant_types_supported"])
            r = await c.get("/.well-known/oauth-protected-resource/diary/mcp")
            # path-suffixed metadata for /diary/mcp resource
            if r.status_code != 200:
                r = await c.get("/.well-known/oauth-protected-resource/mcp")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["authorization_servers"], [ISSUER])

    async def test_full_flow_and_audience_isolation(self):
        async with self.client() as c:
            client_id = await self.register(c)
            code, verifier = await self.authorize(
                c, client_id, "https://claude.test/callback", DIARY, "diary:read")
            r = await self.exchange(c, client_id, "https://claude.test/callback",
                                    code, verifier, DIARY)
            self.assertEqual(r.status_code, 200, r.text)
            tokens = r.json()
            self.assertIn("refresh_token", tokens)
            verifier_obj = TokenVerifier(self.config, self.store,
                                         self.provider.key.public_key())
            claims = verifier_obj.verify(tokens["access_token"], DIARY, "diary:read")
            self.assertEqual(claims["sub"], "hoja:user:demo")
            # Diary token must never work for FoodCall (phone ordering).
            self.assertIsNone(verifier_obj.verify(
                tokens["access_token"], FOODCALL, "foodcall"))
            # Code is single-use.
            r2 = await self.exchange(c, client_id, "https://claude.test/callback",
                                     code, verifier, DIARY)
            self.assertNotEqual(r2.status_code, 200)
            self.tokens = tokens
            self.client_id = client_id

    async def test_refresh_rotation_reuse_and_revoke(self):
        async with self.client() as c:
            client_id = await self.register(c)
            code, verifier = await self.authorize(
                c, client_id, "https://claude.test/callback", DIARY, "diary:read")
            tokens = (await self.exchange(
                c, client_id, "https://claude.test/callback", code, verifier, DIARY)).json()
            r = await c.post("/oauth/token", data={
                "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                "client_id": client_id})
            self.assertEqual(r.status_code, 200, r.text)
            rotated = r.json()
            self.assertNotEqual(rotated["refresh_token"], tokens["refresh_token"])
            # Reusing the old refresh token revokes the family.
            r = await c.post("/oauth/token", data={
                "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                "client_id": client_id})
            self.assertNotEqual(r.status_code, 200)
            r = await c.post("/oauth/token", data={
                "grant_type": "refresh_token", "refresh_token": rotated["refresh_token"],
                "client_id": client_id})
            self.assertNotEqual(r.status_code, 200)

    async def test_chatgpt_client_still_authorizes_foodcall_only(self):
        async with self.client() as c:
            code, verifier = await self.authorize(
                c, CHATGPT_CLIENT_ID, CHATGPT_CALLBACK, FOODCALL, "foodcall",
                subject="hoja:user:owner")
            r = await self.exchange(c, CHATGPT_CLIENT_ID, CHATGPT_CALLBACK,
                                    code, verifier, FOODCALL)
            self.assertEqual(r.status_code, 200, r.text)
            # …but cannot obtain diary scopes/resource.
            verifier2, challenge = pkce()
            r = await c.get("/oauth/authorize", params={
                "response_type": "code", "client_id": CHATGPT_CLIENT_ID,
                "redirect_uri": CHATGPT_CALLBACK, "code_challenge": challenge,
                "code_challenge_method": "S256", "resource": DIARY,
                "scope": "diary:read"})
            location = r.headers.get("location", "")
            self.assertIn("error=", location)
            self.assertNotIn("code=", location)

    async def test_challenge_metadata_identifies_diary_resource(self):
        for resources in ({DIARY: DIARY_SCOPES}, self.config.resources):
            with self.subTest(resources=resources):
                config = AuthConfig(issuer=ISSUER, resources=resources,
                                    signing_key_pem=self.config.signing_key_pem)
                app, _ = build_app(config, self.store, authenticator,
                                   InMemoryPlaceRepository(), DIARY)
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                             base_url=ISSUER) as c:
                    challenge = await c.post("/mcp", json={})
                    metadata_url = re.search(
                        r'resource_metadata="([^"]+)"',
                        challenge.headers["www-authenticate"]).group(1)
                    metadata = await c.get(metadata_url)
                    self.assertEqual(metadata.status_code, 200)
                    self.assertEqual(metadata.json()["resource"], DIARY)
                    self.assertEqual(metadata.json()["scopes_supported"], DIARY_SCOPES)

    async def test_authorization_code_survives_store_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "auth.sqlite")
            first_store = SQLiteStore(path)
            app, _ = build_app(self.config, first_store, authenticator,
                               InMemoryPlaceRepository(), DIARY)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url=ISSUER) as c:
                client_id = await self.register(c)
                code, verifier = await self.authorize(
                    c, client_id, "https://claude.test/callback", DIARY, "diary:read")
            first_store.db.close()
            second_store = SQLiteStore(path)
            try:
                app, _ = build_app(self.config, second_store, authenticator,
                                   InMemoryPlaceRepository(), DIARY)
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                             base_url=ISSUER) as c:
                    response = await self.exchange(
                        c, client_id, "https://claude.test/callback", code, verifier, DIARY)
                    self.assertEqual(response.status_code, 200, response.text)
                    replay = await self.exchange(
                        c, client_id, "https://claude.test/callback", code, verifier, DIARY)
                    self.assertEqual(replay.status_code, 400)
            finally:
                second_store.db.close()

    async def test_unauthorized_mcp_401(self):
        async with self.client() as c:
            r = await c.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                           "method": "tools/list"})
            self.assertEqual(r.status_code, 401)
            self.assertIn("resource_metadata", r.headers.get("www-authenticate", ""))


if __name__ == "__main__":
    unittest.main()
