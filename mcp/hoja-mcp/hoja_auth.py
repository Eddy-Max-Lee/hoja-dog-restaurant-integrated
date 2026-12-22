"""Multi-user, multi-client OAuth 2.1 authorization core for Hoja MCP services.

Generalizes the single-owner FoodCall issuer (mcp/foodcall-mcp/foodcall_oauth.py)
without changing FoodCall behaviour:

* multiple clients: pre-registered (incl. the existing ChatGPT CIMD client),
  Client ID Metadata Documents (CIMD) and Dynamic Client Registration (DCR);
* multiple resources with audience isolation (e.g. the diary MCP and the
  FoodCall MCP never accept each other's tokens);
* multiple subjects: the consent step delegates identity to an injected
  authenticator (production: the existing web LINE/Google login session);
* scopes per resource, refresh-token rotation with reuse detection,
  revocation, and a persistence interface (SQLite implementation included;
  swap for PostgreSQL in production by implementing the same Store API).

This module never reads production secrets. The signing key and the
authenticator are injected by the deployment entrypoint.
"""
from __future__ import annotations

import hashlib
import html as _html
import hmac
import json
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import jwt
from cryptography.hazmat.primitives import serialization
from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import ClientAuthenticator
from mcp.server.auth.provider import AuthorizationCode, AuthorizeError, TokenError
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route

CHATGPT_CLIENT_ID = "https://chatgpt.com/oauth/client.json"
CHATGPT_CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect"
CONSENT_COOKIE = "hoja_oauth_consent"
PRIVATE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
}

SCOPE_LABELS = {
    "diary:read": "讀取你的食記",
    "diary:write": "新增與修改食記",
    "group:share": "分享到 LINE 群組",
}

# Visual style mirrors web/templates/account.html (warm panel, green primary).
_PAGE_CSS = """
:root{--bg:#efe7da;--panel:#fff7ec;--line:#c8b79f;--text:#3d3124;--sub:#6a5a45;
--green:#557a54;--green2:#8bb089;--btn:#f7f1e7;--btn-text:#5f4d38}
@media (prefers-color-scheme:dark){:root{--bg:#211a13;--panel:#2e251b;--line:#57452f;
--text:#f0e6d6;--sub:#c4b096;--btn:#3a2f22;--btn-text:#e8dcc6}}
*{box-sizing:border-box}
body{font-family:"Noto Sans TC","Microsoft JhengHei",sans-serif;background:var(--bg);
color:var(--text);margin:0;padding:20px 14px;line-height:1.55}
.card{max-width:480px;margin:24px auto;background:var(--panel);border:1px solid var(--line);
border-radius:16px;padding:24px 20px}
h1{margin:0 0 6px;font-size:22px}
.account{color:var(--sub);font-size:14px;margin:0 0 16px}
ul.scopes{list-style:none;margin:0 0 16px;padding:0}
ul.scopes li{padding:10px 12px;border:1px solid var(--line);border-radius:10px;margin:8px 0}
.note{color:var(--sub);font-size:13px;margin:0 0 20px}
.buttons{display:flex;flex-direction:column;gap:10px}
button{min-height:52px;padding:12px 16px;border-radius:12px;font-size:16px;cursor:pointer;
border:1px solid #8b6a4d;background:var(--btn);color:var(--btn-text)}
button.primary{background:linear-gradient(135deg,var(--green2),var(--green));
border-color:#4f6b4f;color:#f4f8f0;font-weight:700}
"""


def _page(title: str, body: str) -> str:
    return (
        '<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{_html.escape(title)}</title><style>{_PAGE_CSS}</style></head>"
        f'<body><main class="card">{body}</main></body></html>'
    )


def _message_page(message: str) -> str:
    return _page("貪吃狗授權", f"<h1>貪吃狗授權</h1><p>{_html.escape(message)}</p>")


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _with_query(url: str, **fields) -> str:
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.extend((k, v) for k, v in fields.items() if v is not None)
    return urlunsplit(parts._replace(query=urlencode(query)))


@dataclass
class ClientRecord:
    client_id: str
    redirect_uris: list
    scopes: list
    resources: list
    name: str = ""
    token_endpoint_auth_method: str = "none"

    def to_sdk(self) -> OAuthClientInformationFull:
        return OAuthClientInformationFull(
            client_id=self.client_id,
            redirect_uris=self.redirect_uris,
            scope=" ".join(self.scopes),
            token_endpoint_auth_method=self.token_endpoint_auth_method,
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
        )


class Store:
    """Persistence interface. Production should back this with PostgreSQL."""

    def get_client(self, client_id): raise NotImplementedError
    def put_client(self, client: ClientRecord): raise NotImplementedError
    def put_pending(self, ident, expires_at, payload: dict): raise NotImplementedError
    def get_pending(self, ident): raise NotImplementedError
    def pop_pending(self, ident): raise NotImplementedError
    def put_code(self, code_hash, expires_at, payload: dict): raise NotImplementedError
    def get_code(self, code_hash): raise NotImplementedError
    def pop_code(self, code_hash): raise NotImplementedError
    def put_refresh(self, token_hash, family, expires_at, payload: dict): raise NotImplementedError
    def get_refresh(self, token_hash): raise NotImplementedError
    def revoke_refresh_family(self, family): raise NotImplementedError
    def revoke_refresh(self, token_hash): raise NotImplementedError
    def denylist_jti(self, jti, expires_at): raise NotImplementedError
    def is_denylisted(self, jti) -> bool: raise NotImplementedError


class SQLiteStore(Store):
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS clients(client_id TEXT PRIMARY KEY, data TEXT);
            CREATE TABLE IF NOT EXISTS pending(ident TEXT PRIMARY KEY, expires_at REAL, data TEXT);
            CREATE TABLE IF NOT EXISTS codes(code_hash TEXT PRIMARY KEY, expires_at REAL, data TEXT);
            CREATE TABLE IF NOT EXISTS refresh(token_hash TEXT PRIMARY KEY, family TEXT,
                expires_at REAL, revoked INTEGER DEFAULT 0, data TEXT);
            CREATE TABLE IF NOT EXISTS denylist(jti TEXT PRIMARY KEY, expires_at REAL);
            """
        )
        self.db.commit()

    def get_client(self, client_id):
        row = self.db.execute("SELECT data FROM clients WHERE client_id=?", (client_id,)).fetchone()
        return ClientRecord(**json.loads(row[0])) if row else None

    def put_client(self, client):
        self.db.execute("INSERT OR REPLACE INTO clients VALUES (?,?)",
                        (client.client_id, json.dumps(client.__dict__)))
        self.db.commit()

    def put_pending(self, ident, expires_at, payload):
        self.db.execute("INSERT OR REPLACE INTO pending VALUES (?,?,?)",
                        (ident, expires_at, json.dumps(payload)))
        self.db.commit()

    def get_pending(self, ident):
        row = self.db.execute("SELECT expires_at,data FROM pending WHERE ident=?", (ident,)).fetchone()
        if not row or row[0] <= time.time():
            return None
        return json.loads(row[1])

    def pop_pending(self, ident):
        data = self.get_pending(ident)
        self.db.execute("DELETE FROM pending WHERE ident=?", (ident,))
        self.db.commit()
        return data

    def put_code(self, code_hash, expires_at, payload):
        self.db.execute("INSERT OR REPLACE INTO codes VALUES (?,?,?)",
                        (code_hash, expires_at, json.dumps(payload)))
        self.db.commit()

    def get_code(self, code_hash):
        row = self.db.execute("SELECT expires_at,data FROM codes WHERE code_hash=?", (code_hash,)).fetchone()
        if not row or row[0] <= time.time():
            return None
        return {"expires_at": row[0], "payload": json.loads(row[1])}

    def pop_code(self, code_hash):
        # Serialize consumption across workers sharing the SQLite database.
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            record = self.get_code(code_hash)
            self.db.execute("DELETE FROM codes WHERE code_hash=?", (code_hash,))
        return record["payload"] if record else None

    def put_refresh(self, token_hash, family, expires_at, payload):
        self.db.execute("INSERT OR REPLACE INTO refresh VALUES (?,?,?,0,?)",
                        (token_hash, family, expires_at, json.dumps(payload)))
        self.db.commit()

    def get_refresh(self, token_hash):
        row = self.db.execute(
            "SELECT family,expires_at,revoked,data FROM refresh WHERE token_hash=?", (token_hash,)
        ).fetchone()
        if not row:
            return None
        return {"family": row[0], "expires_at": row[1], "revoked": bool(row[2]),
                "payload": json.loads(row[3])}

    def revoke_refresh_family(self, family):
        self.db.execute("UPDATE refresh SET revoked=1 WHERE family=?", (family,))
        self.db.commit()

    def revoke_refresh(self, token_hash):
        self.db.execute("UPDATE refresh SET revoked=1 WHERE token_hash=?", (token_hash,))
        self.db.commit()

    def denylist_jti(self, jti, expires_at):
        self.db.execute("INSERT OR REPLACE INTO denylist VALUES (?,?)", (jti, expires_at))
        self.db.commit()

    def is_denylisted(self, jti):
        row = self.db.execute("SELECT expires_at FROM denylist WHERE jti=?", (jti,)).fetchone()
        return bool(row and row[0] > time.time())


# Authenticator: given the consent request, return the signed-in Hoja subject
# (e.g. "hoja:user:123") or None. Production wires this to the web app's
# LINE Login / Google session cookie; tests inject a stub.
Authenticator = Callable[[Request], Awaitable[Optional[str]]]
# CIMD fetcher: given an https client_id URL, return its metadata dict.
CimdFetcher = Callable[[str], Awaitable[dict]]


@dataclass
class AuthConfig:
    issuer: str
    resources: dict  # resource URI -> list of scopes
    signing_key_pem: bytes
    access_token_lifetime: int = 3600
    refresh_token_lifetime: int = 30 * 24 * 3600
    code_lifetime: int = 90
    consent_lifetime: int = 300
    # Where to send a signed-out user from the consent page, e.g.
    # "https://twtools.xyz/u/redirect" (the web LINE Login entry). The
    # consent path is appended as ?next=... so login returns here.
    # Must be a site-relative path or same-origin as the issuer.
    login_url: str = ""


class HojaAuthorization:
    def __init__(self, config: AuthConfig, store: Store, authenticator: Authenticator,
                 cimd_fetcher: Optional[CimdFetcher] = None):
        self.cfg = config
        self.store = store
        self.authenticator = authenticator
        self.cimd_fetcher = cimd_fetcher
        self.key = serialization.load_pem_private_key(config.signing_key_pem, password=None)
        public = self.key.public_key()
        der = public.public_bytes(serialization.Encoding.DER,
                                  serialization.PublicFormat.SubjectPublicKeyInfo)
        self.kid = hashlib.sha256(der).hexdigest()[:32]
        self.jwk = jwt.algorithms.RSAAlgorithm.to_jwk(public, as_dict=True)
        self.jwk.update(kid=self.kid, alg="RS256", use="sig")

    # ---- client registry -------------------------------------------------
    async def get_client(self, client_id):
        record = self.store.get_client(client_id)
        if record is None and client_id.startswith("https://") and self.cimd_fetcher:
            record = await self._register_cimd(client_id)
        return record.to_sdk() if record else None

    async def _register_cimd(self, client_id: str) -> Optional[ClientRecord]:
        try:
            meta = await self.cimd_fetcher(client_id)
        except Exception:
            return None
        if meta.get("client_id") != client_id:
            return None
        redirects = meta.get("redirect_uris") or []
        if not redirects or any(not u.startswith("https://") for u in redirects):
            return None
        record = ClientRecord(
            client_id=client_id, redirect_uris=redirects,
            scopes=(meta.get("scope") or "").split() or
                   [s for scopes in self.cfg.resources.values() for s in scopes],
            resources=list(self.cfg.resources), name=meta.get("client_name", ""),
        )
        self.store.put_client(record)
        return record

    def register_client(self, body: dict) -> ClientRecord:
        """Dynamic Client Registration (RFC 7591), public clients only."""
        redirects = body.get("redirect_uris") or []
        if not redirects or any(not u.startswith("https://") for u in redirects):
            raise ValueError("redirect_uris must be https URLs")
        requested = (body.get("scope") or "").split()
        allowed = [s for scopes in self.cfg.resources.values() for s in scopes]
        scopes = [s for s in requested if s in allowed] or allowed
        record = ClientRecord(
            client_id="hoja-" + secrets.token_urlsafe(18),
            redirect_uris=redirects, scopes=scopes,
            resources=list(self.cfg.resources), name=body.get("client_name", ""),
        )
        self.store.put_client(record)
        return record

    # ---- authorization code flow ----------------------------------------
    async def authorize(self, client, params):
        record = self.store.get_client(client.client_id)
        if record is None:
            raise AuthorizeError("invalid_client", "Unknown client")
        if params.resource not in self.cfg.resources or params.resource not in record.resources:
            raise AuthorizeError("invalid_target", "Unknown or disallowed resource")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", params.code_challenge or ""):
            raise AuthorizeError("invalid_request", "S256 PKCE challenge required")
        if not params.redirect_uri_provided_explicitly:
            raise AuthorizeError("invalid_request", "Explicit redirect_uri required")
        scopes = params.scopes or []
        if not set(scopes) <= set(self.cfg.resources[params.resource]) or \
                not set(scopes) <= set(record.scopes):
            raise AuthorizeError("invalid_scope", "Scope not allowed for this resource/client")
        ident = secrets.token_urlsafe(32)
        self.store.put_pending(ident, time.time() + self.cfg.consent_lifetime, {
            "client_id": client.client_id, "redirect_uri": str(params.redirect_uri),
            "code_challenge": params.code_challenge, "resource": params.resource,
            "scopes": scopes, "state": params.state,
        })
        return _with_query(self.cfg.issuer + "/oauth/consent", request=ident)

    async def load_authorization_code(self, client, authorization_code):
        record = self.store.get_code(_hash(authorization_code))
        if record is None:
            return None
        payload = record["payload"]
        return AuthorizationCode(
            code=authorization_code, scopes=payload["scopes"],
            expires_at=record["expires_at"], client_id=payload["client_id"],
            code_challenge=payload["code_challenge"],
            redirect_uri=payload["redirect_uri"], redirect_uri_provided_explicitly=True,
            resource=payload["resource"], subject=payload["subject"],
        )

    async def exchange_authorization_code(self, client, authorization_code):
        payload = self.store.pop_code(_hash(authorization_code.code))
        if payload is None:
            raise TokenError("invalid_grant", "Code expired or already used")
        return self._issue(payload, family=secrets.token_urlsafe(16))

    async def load_refresh_token(self, client, refresh_token):
        from mcp.server.auth.provider import RefreshToken
        row = self.store.get_refresh(_hash(refresh_token))
        if not row:
            return None
        p = row["payload"]
        return RefreshToken(token=refresh_token, client_id=p["client_id"],
                            scopes=p["scopes"], expires_at=int(row["expires_at"]))

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        row = self.store.get_refresh(_hash(refresh_token.token))
        if not row or row["expires_at"] <= time.time():
            raise TokenError("invalid_grant", "Refresh token expired")
        if row["revoked"]:
            # Reuse of a rotated token: revoke the whole family.
            self.store.revoke_refresh_family(row["family"])
            raise TokenError("invalid_grant", "Refresh token reuse detected")
        self.store.revoke_refresh(_hash(refresh_token.token))
        payload = dict(row["payload"])
        if scopes:
            if not set(scopes) <= set(payload["scopes"]):
                raise TokenError("invalid_scope", "Cannot widen scope on refresh")
            payload["scopes"] = scopes
        return self._issue(payload, family=row["family"])

    def _issue(self, payload: dict, family: str) -> OAuthToken:
        issued = int(time.time())
        claims = {
            "iss": self.cfg.issuer, "aud": payload["resource"], "sub": payload["subject"],
            "scope": " ".join(payload["scopes"]), "client_id": payload["client_id"],
            "iat": issued, "exp": issued + self.cfg.access_token_lifetime,
            "jti": secrets.token_urlsafe(16),
        }
        access = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": self.kid})
        refresh = secrets.token_urlsafe(48)
        self.store.put_refresh(_hash(refresh), family,
                               issued + self.cfg.refresh_token_lifetime, payload)
        return OAuthToken(access_token=access, token_type="Bearer",
                          expires_in=self.cfg.access_token_lifetime,
                          scope=claims["scope"], refresh_token=refresh)

    def _login_redirect(self, ident: str):
        """302 to the Hoja login page, returning to this consent request.

        Only a site-relative login_url or one on the issuer origin is
        honoured, and `next` is built here from the pending-request id, so
        neither value can become an open redirect.
        """
        login_url = (self.cfg.login_url or "").strip()
        if not login_url or not re.fullmatch(r"[A-Za-z0-9_-]+", ident or ""):
            return None
        parts = urlsplit(login_url)
        if parts.scheme or parts.netloc:
            issuer = urlsplit(self.cfg.issuer)
            if (parts.scheme, parts.netloc) != (issuer.scheme, issuer.netloc):
                return None
        elif not login_url.startswith("/") or login_url.startswith("//"):
            return None
        target = _with_query(login_url, next=f"/oauth/consent?request={ident}")
        return RedirectResponse(target, status_code=302, headers=PRIVATE_HEADERS)

    # ---- consent ----------------------------------------------------------
    async def consent(self, request: Request):
        if request.method == "GET":
            ident = request.query_params.get("request", "")
            pending = self.store.get_pending(ident)
            if not pending:
                return HTMLResponse(_message_page("授權請求已失效，請回應用程式重新連線。"), 400, PRIVATE_HEADERS)
            subject = await self.authenticator(request)
            if not subject:
                login = self._login_redirect(ident)
                if login:
                    return login
                return HTMLResponse(_message_page("請先登入貪吃狗後再重新連線。"), 401, PRIVATE_HEADERS)
            # Never render the raw subject / LINE user id on this page.
            scope_items = "".join(
                f"<li>{_html.escape(SCOPE_LABELS.get(scope, scope))}</li>"
                for scope in pending["scopes"]
            )
            html = _page(
                "貪吃狗授權",
                "<h1>🐶 允許連接貪吃狗食記</h1>"
                '<p class="account">你的貪吃狗帳號</p>'
                "<p>Muse 將取得以下權限：</p>"
                f'<ul class="scopes">{scope_items}</ul>'
                '<p class="note">授權後，Muse 可依上述權限存取你的食記。'
                "你之後可隨時在 Muse 的連接器設定中中斷連接。</p>"
                '<form method="post" action="/oauth/consent">'
                f'<input type="hidden" name="request" value="{_html.escape(ident, quote=True)}">'
                '<div class="buttons">'
                '<button class="primary" type="submit" name="decision" value="allow">授權連接</button>'
                '<button type="submit" name="decision" value="deny">拒絕</button>'
                "</div></form>",
            )
            headers = dict(PRIVATE_HEADERS)
            headers["Referrer-Policy"] = "same-origin"
            headers["Content-Security-Policy"] = (
                f"default-src 'none'; style-src 'unsafe-inline'; form-action 'self' {pending['redirect_uri']}; "
                "frame-ancestors 'none'; base-uri 'none'"
            )
            response = HTMLResponse(html, headers=headers)
            response.set_cookie(CONSENT_COOKIE, ident, max_age=self.cfg.consent_lifetime,
                                secure=True, httponly=True, samesite="strict")
            return response

        if request.headers.get("origin") != self.cfg.issuer:
            return HTMLResponse(_message_page("無法驗證授權表單來源。"), 403, PRIVATE_HEADERS)
        ident = request.cookies.get(CONSENT_COOKIE, "")
        form = await request.form()
        if form.get("request") != ident:
            return HTMLResponse(_message_page("授權表單已更新，請重新連線。"), 400, PRIVATE_HEADERS)
        pending = self.store.pop_pending(ident)
        if not pending:
            return HTMLResponse(_message_page("授權請求已失效，請重新連線。"), 400, PRIVATE_HEADERS)
        fields = {"iss": self.cfg.issuer, "state": pending.get("state")}
        if form.get("decision") == "allow":
            subject = await self.authenticator(request)
            if not subject:
                return HTMLResponse(_message_page("請先登入貪吃狗後再重新連線。"), 401, PRIVATE_HEADERS)
            code = secrets.token_urlsafe(32)
            payload = dict(pending, subject=subject)
            self.store.put_code(_hash(code), time.time() + self.cfg.code_lifetime, payload)
            fields["code"] = code
        else:
            fields["error"] = "access_denied"
        response = RedirectResponse(_with_query(pending["redirect_uri"], **fields),
                                    status_code=303, headers=PRIVATE_HEADERS)
        response.delete_cookie(CONSENT_COOKIE, secure=True, httponly=True, samesite="strict")
        return response


class TokenVerifier:
    """Resource-server side: validates audience, scope, expiry, denylist."""

    def __init__(self, config: AuthConfig, store: Store, public_key):
        self.cfg, self.store, self.public_key = config, store, public_key

    def verify(self, token: str, resource: str, required_scope: str) -> Optional[dict]:
        try:
            claims = jwt.decode(token, self.public_key, algorithms=["RS256"],
                                audience=resource, issuer=self.cfg.issuer,
                                options={"require": ["exp", "iss", "aud", "sub"]})
        except Exception:
            return None
        if required_scope not in str(claims.get("scope", "")).split():
            return None
        if self.store.is_denylisted(claims.get("jti", "")):
            return None
        return claims


def oauth_routes(provider: HojaAuthorization):
    cfg = provider.cfg
    authorization = AuthorizationHandler(provider)
    token_handler = TokenHandler(provider, ClientAuthenticator(provider))
    all_scopes = sorted({s for scopes in cfg.resources.values() for s in scopes})

    async def discovery(request):
        return JSONResponse({
            "issuer": cfg.issuer,
            "authorization_endpoint": cfg.issuer + "/oauth/authorize",
            "token_endpoint": cfg.issuer + "/oauth/token",
            "registration_endpoint": cfg.issuer + "/oauth/register",
            "revocation_endpoint": cfg.issuer + "/oauth/revoke",
            "jwks_uri": cfg.issuer + "/oauth/jwks",
            "scopes_supported": all_scopes,
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_methods_supported": ["none"],
            "code_challenge_methods_supported": ["S256"],
            "authorization_response_iss_parameter_supported": True,
            "client_id_metadata_document_supported": True,
        })

    async def authorize(request):
        response = await authorization.handle(request)
        location = response.headers.get("location", "")
        if location and "code=" in location and "iss=" not in location:
            response.headers["location"] = _with_query(location, iss=cfg.issuer)
        response.headers.update(PRIVATE_HEADERS)
        return response

    async def token(request):
        form = await request.form()
        grant = form.get("grant_type")
        if grant == "authorization_code":
            if len(form.getlist("resource")) != 1 or \
                    form.get("resource") not in cfg.resources or \
                    not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", str(form.get("code_verifier", ""))):
                return JSONResponse({"error": "invalid_request"}, 400, PRIVATE_HEADERS)
        return await token_handler.handle(request)

    async def register(request):
        try:
            body = await request.json()
            record = provider.register_client(body)
        except Exception as exc:
            return JSONResponse({"error": "invalid_client_metadata",
                                 "error_description": str(exc)}, 400, PRIVATE_HEADERS)
        return JSONResponse({
            "client_id": record.client_id, "redirect_uris": record.redirect_uris,
            "scope": " ".join(record.scopes), "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none",
        }, status_code=201, headers=PRIVATE_HEADERS)

    async def revoke(request):
        form = await request.form()
        value = str(form.get("token", ""))
        if value:
            provider.store.revoke_refresh(_hash(value))
            try:
                claims = jwt.decode(value, options={"verify_signature": False})
                if claims.get("jti"):
                    provider.store.denylist_jti(claims["jti"], claims.get("exp", time.time() + 3600))
            except Exception:
                pass
        return JSONResponse({}, headers=PRIVATE_HEADERS)

    async def jwks(request):
        return JSONResponse({"keys": [provider.jwk]})

    def protected_resource(resource: str):
        async def handler(request):
            return JSONResponse({
                "resource": resource,
                "authorization_servers": [cfg.issuer],
                "scopes_supported": cfg.resources[resource],
                "bearer_methods_supported": ["header"],
            })
        return handler

    routes = [
        Route("/.well-known/oauth-authorization-server", discovery),
        Route("/oauth/authorize", authorize),
        Route("/oauth/consent", provider.consent, methods=["GET", "POST"]),
        Route("/oauth/token", token, methods=["POST"]),
        Route("/oauth/register", register, methods=["POST"]),
        Route("/oauth/revoke", revoke, methods=["POST"]),
        Route("/oauth/jwks", jwks),
    ]
    for resource in cfg.resources:
        path = urlsplit(resource).path.rstrip("/")
        routes.append(Route(f"/.well-known/oauth-protected-resource{path}",
                            protected_resource(resource)))
    return routes
