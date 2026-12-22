"""加入 Muse flow: signed-out consent redirects to Hoja login and back,
and the production authenticator reads the web session cookie."""
import hashlib
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from flask.json.tag import TaggedJSONSerializer
from itsdangerous import URLSafeTimedSerializer

from hoja_auth import AuthConfig, HojaAuthorization, SQLiteStore, oauth_routes
from starlette.applications import Starlette
from web_session import make_web_session_authenticator, subject_from_session_cookie

ISSUER = "https://twtools.xyz"
SECRET = "test-only-secret"


def flask_session_cookie(data, secret=SECRET):
    serializer = URLSafeTimedSerializer(
        secret, salt="cookie-session", serializer=TaggedJSONSerializer(),
        signer_kwargs={"key_derivation": "hmac", "digest_method": hashlib.sha1})
    return serializer.dumps(data)


def make_provider(login_url, authenticator):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM,
                            serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    config = AuthConfig(issuer=ISSUER,
                        resources={ISSUER + "/mcp": ["diary:read"]},
                        signing_key_pem=pem, login_url=login_url)
    return HojaAuthorization(config, SQLiteStore(), authenticator)


class WebSessionTests(unittest.TestCase):
    def test_reads_line_user_id_from_foodiedog_session(self):
        cookie = flask_session_cookie({"line_user_id": "Uabc123"})
        self.assertEqual(subject_from_session_cookie(cookie, SECRET),
                         "hoja:user:Uabc123")

    def test_wrong_secret_or_missing_user_is_signed_out(self):
        cookie = flask_session_cookie({"line_user_id": "Uabc123"})
        self.assertIsNone(subject_from_session_cookie(cookie, "other-secret"))
        self.assertIsNone(subject_from_session_cookie(
            flask_session_cookie({"user_id": "Uabc123"}), SECRET))
        self.assertIsNone(subject_from_session_cookie("", SECRET))


class ConsentLoginRedirectTests(unittest.IsolatedAsyncioTestCase):
    async def consent(self, provider):
        provider.store.put_pending("req123", 9999999999, {
            "scopes": ["diary:read"], "redirect_uri": "https://claude.test/cb"})
        app = Starlette(routes=oauth_routes(provider))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=ISSUER,
                                     follow_redirects=False) as c:
            return await c.get("/oauth/consent", params={"request": "req123"})

    async def test_signed_out_redirects_to_login_with_return(self):
        provider = make_provider(ISSUER + "/u/redirect",
                                 make_web_session_authenticator(SECRET))
        r = await self.consent(provider)
        self.assertEqual(r.status_code, 302)
        parts = urlsplit(r.headers["location"])
        self.assertEqual((parts.scheme, parts.netloc, parts.path),
                         ("https", "twtools.xyz", "/u/redirect"))
        self.assertEqual(parse_qs(parts.query)["next"],
                         ["/oauth/consent?request=req123"])

    async def test_cross_origin_login_url_is_not_honoured(self):
        provider = make_provider("https://evil.example/login",
                                 make_web_session_authenticator(SECRET))
        r = await self.consent(provider)
        self.assertEqual(r.status_code, 401)

    async def test_signed_in_session_sees_consent(self):
        provider = make_provider(ISSUER + "/u/redirect",
                                 make_web_session_authenticator(SECRET))
        provider.store.put_pending("req123", 9999999999, {
            "scopes": ["diary:read"], "redirect_uri": "https://claude.test/cb"})
        app = Starlette(routes=oauth_routes(provider))
        transport = httpx.ASGITransport(app=app)
        cookie = flask_session_cookie({"line_user_id": "Uabc123"})
        async with httpx.AsyncClient(
                transport=transport, base_url=ISSUER, follow_redirects=False,
                cookies={"foodiedog_session": cookie}) as c:
            r = await c.get("/oauth/consent", params={"request": "req123"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Uabc123", r.text)  # raw subject is never rendered
        self.assertIn("你的貪吃狗帳號", r.text)


if __name__ == "__main__":
    unittest.main()
