"""Single-owner OAuth issuer for the FoodCall Mock service."""
import hashlib
import hmac
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import jwt
from cryptography.hazmat.primitives import serialization
from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import ClientAuthenticator
from mcp.server.auth.provider import AuthorizationCode, AuthorizeError, TokenError
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route

CLIENT_ID = "https://chatgpt.com/oauth/client.json"
CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect"
COOKIE = "__Host-foodcall-consent"
CONSENT_LIFETIME = 300
CODE_LIFETIME = 90
TOKEN_LIFETIME = 3600
MAX_PENDING = 128
PRIVATE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
}


def with_query(url, **fields):
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.extend((name, value) for name, value in fields.items() if value is not None)
    return urlunsplit(parts._replace(query=urlencode(query)))


class OwnerAuthorization:
    def __init__(self, issuer, resource, subject, scope):
        self.issuer = issuer
        self.resource = resource
        self.subject = subject
        self.scope = scope
        credentials = Path(os.environ["CREDENTIALS_DIRECTORY"])
        pem = (credentials / "oauth-signing.pem").read_bytes()
        self.key = serialization.load_pem_private_key(pem, password=None)
        self.owner_digest = (credentials / "oauth-owner.sha256").read_text().strip()
        public_key = self.key.public_key()
        public_der = public_key.public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        self.kid = hashlib.sha256(public_der).hexdigest()[:32]
        self.jwk = jwt.algorithms.RSAAlgorithm.to_jwk(public_key, as_dict=True)
        self.jwk.update(kid=self.kid, alg="RS256", use="sig")
        self.client = OAuthClientInformationFull(
            client_id=CLIENT_ID, redirect_uris=[CALLBACK], scope=scope,
            token_endpoint_auth_method="none", grant_types=["authorization_code"],
            response_types=["code"],
        )
        self.pending = {}
        self.codes = {}

    async def get_client(self, client_id):
        return self.client if client_id == CLIENT_ID else None

    async def authorize(self, client, params):
        if params.resource != self.resource or not re.fullmatch(r"[A-Za-z0-9_-]{43}", params.code_challenge):
            raise AuthorizeError("invalid_request", "Expected the FoodCall resource and an S256 challenge")
        if not params.redirect_uri_provided_explicitly:
            raise AuthorizeError("invalid_request", "An explicit redirect_uri is required")
        current_time = time.time()
        self.pending = {key: value for key, value in self.pending.items() if value[0] > current_time}
        if len(self.pending) >= MAX_PENDING:
            raise AuthorizeError("temporarily_unavailable", "Too many pending authorizations")
        identifier = secrets.token_urlsafe(32)
        self.pending[identifier] = (current_time + CONSENT_LIFETIME, params)
        return with_query(self.issuer + "/oauth/consent", request=identifier)

    async def load_authorization_code(self, client, authorization_code):
        return self.codes.get(authorization_code)

    async def exchange_authorization_code(self, client, authorization_code):
        current = self.codes.pop(authorization_code.code, None)
        if current is None or current.expires_at <= time.time():
            raise TokenError("invalid_grant", "Authorization code expired or already used")
        issued = int(time.time())
        claims = {
            "iss": self.issuer, "aud": self.resource, "sub": self.subject,
            "scope": self.scope, "client_id": CLIENT_ID, "iat": issued,
            "exp": issued + TOKEN_LIFETIME, "jti": secrets.token_urlsafe(16),
        }
        token = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": self.kid, "typ": "at+jwt"})
        return OAuthToken(access_token=token, token_type="Bearer", expires_in=TOKEN_LIFETIME, scope=self.scope)

    async def consent(self, request):
        if request.method == "GET":
            identifier = request.query_params.get("request", "")
            pending = self.pending.get(identifier)
            if not pending or pending[0] <= time.time():
                return HTMLResponse("授權請求已失效，請回 ChatGPT 重新連線。", 400, PRIVATE_HEADERS)
            response = HTMLResponse(
                '<!doctype html><html lang="zh-Hant"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<title>FoodCall 授權</title><main><h1>允許 ChatGPT 使用 FoodCall Mock</h1>'
                '<p>此權限可建立及執行模擬計畫，並查看 FoodCall 的模擬紀錄。</p>'
                '<form method="post" action="/oauth/consent">'
                f'<input type="hidden" name="request" value="{identifier}">'
                '<label>FoodCall 擁有者授權碼 <input type="password" name="owner_code" required></label>'
                '<button type="submit" name="decision" value="allow">授權</button>'
                '<button type="submit" name="decision" value="deny" formnovalidate>拒絕</button>'
                '</form></main></html>',
                headers={
                    **PRIVATE_HEADERS,
                    # A native POST form sends Origin: null under no-referrer.
                    "Referrer-Policy": "same-origin",
                    # Chromium also checks form-action on the OAuth redirect.
                    "Content-Security-Policy": (
                        f"default-src 'none'; form-action 'self' {CALLBACK}; "
                        "frame-ancestors 'none'; base-uri 'none'"
                    ),
                },
            )
            response.set_cookie(COOKIE, identifier, max_age=CONSENT_LIFETIME, secure=True,
                                httponly=True, samesite="strict")
            return response

        if request.headers.get("origin") != self.issuer:
            return HTMLResponse("無法驗證授權表單來源。", 403, PRIVATE_HEADERS)
        identifier = request.cookies.get(COOKIE, "")
        pending = self.pending.get(identifier)
        if not pending or pending[0] <= time.time():
            return HTMLResponse("授權請求已失效，請回 ChatGPT 重新連線。", 400, PRIVATE_HEADERS)

        form = await request.form()
        if form.get("request") != identifier:
            return HTMLResponse("授權表單已更新，請回 ChatGPT 重新連線。", 400, PRIVATE_HEADERS)
        decision = form.get("decision")
        if decision == "allow":
            code = form.get("owner_code")
            if not isinstance(code, str) or not hmac.compare_digest(
                hashlib.sha256(code.strip().encode()).hexdigest(), self.owner_digest
            ):
                return HTMLResponse("FoodCall 擁有者授權碼不正確。請返回後重試。", 403, PRIVATE_HEADERS)
        elif decision != "deny":
            return HTMLResponse("請選擇授權或拒絕。", 400, PRIVATE_HEADERS)

        if self.pending.pop(identifier, None) is None:
            return HTMLResponse("授權請求已使用。", 400, PRIVATE_HEADERS)
        params = pending[1]
        fields = {"iss": self.issuer, "state": params.state}
        if decision == "allow":
            current_time = time.time()
            self.codes = {key: value for key, value in self.codes.items() if value.expires_at > current_time}
            if len(self.codes) >= MAX_PENDING:
                fields["error"] = "temporarily_unavailable"
            else:
                code = secrets.token_urlsafe(32)
                self.codes[code] = AuthorizationCode(
                    code=code, scopes=[self.scope], expires_at=current_time + CODE_LIFETIME,
                    client_id=CLIENT_ID, code_challenge=params.code_challenge,
                    redirect_uri=params.redirect_uri, redirect_uri_provided_explicitly=True,
                    resource=self.resource, subject=self.subject,
                )
                fields["code"] = code
        else:
            fields["error"] = "access_denied"
        response = RedirectResponse(with_query(CALLBACK, **fields), status_code=303, headers=PRIVATE_HEADERS)
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
        return response


def oauth_routes(issuer, resource, subject, scope):
    provider = OwnerAuthorization(issuer, resource, subject, scope)
    authorization = AuthorizationHandler(provider)
    token_handler = TokenHandler(provider, ClientAuthenticator(provider))

    async def discovery(request):
        return JSONResponse({
            "issuer": issuer, "authorization_endpoint": issuer + "/oauth/authorize",
            "token_endpoint": issuer + "/oauth/token", "jwks_uri": issuer + "/oauth/jwks",
            "scopes_supported": [scope], "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code"],
            "token_endpoint_auth_methods_supported": ["none"],
            "code_challenge_methods_supported": ["S256"],
            "authorization_response_iss_parameter_supported": True,
            "client_id_metadata_document_supported": True,
        })

    async def authorize(request):
        response = await authorization.handle(request)
        if response.headers.get("location", "").startswith(CALLBACK + "?"):
            response.headers["location"] = with_query(response.headers["location"], iss=issuer)
        response.headers.update(PRIVATE_HEADERS)
        return response

    async def token(request):
        form = await request.form()
        if form.getlist("resource") != [resource] or not re.fullmatch(
            r"[A-Za-z0-9._~-]{43,128}", str(form.get("code_verifier", ""))
        ) or "client_assertion" in form:
            return JSONResponse({"error": "invalid_request"}, 400, PRIVATE_HEADERS)
        return await token_handler.handle(request)

    async def jwks(request):
        return JSONResponse({"keys": [provider.jwk]})

    return [
        Route("/.well-known/oauth-authorization-server", discovery),
        Route("/oauth/authorize", authorize),
        Route("/oauth/consent", provider.consent, methods=["GET", "POST"]),
        Route("/oauth/token", token, methods=["POST"]),
        Route("/oauth/jwks", jwks),
    ]
