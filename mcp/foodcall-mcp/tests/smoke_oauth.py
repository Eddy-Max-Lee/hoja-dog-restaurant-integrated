"""Check the deployed FoodCall Mock issuer and MCP using the real HTTPS endpoint."""
import base64
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

import httpx

ISSUER = "https://foodcall.panoviz.xyz"
RESOURCE = ISSUER + "/mcp"
CLIENT_ID = "https://chatgpt.com/oauth/client.json"
CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect"


def main():
    credential = Path(os.environ.get("FOODCALL_OAUTH_OWNER_FILE", "/etc/foodcall-mcp/oauth-owner-code"))
    owner_code = credential.read_text().strip()
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(24)

    with httpx.Client(base_url=ISSUER, trust_env=False) as browser:
        unauthenticated = browser.post(RESOURCE)
        assert unauthenticated.status_code == 401
        assert "/.well-known/oauth-protected-resource/mcp" in unauthenticated.headers["WWW-Authenticate"]
        protected = browser.get("/.well-known/oauth-protected-resource/mcp").json()
        assert protected["resource"] == RESOURCE and protected["authorization_servers"] == [ISSUER]
        discovery = browser.get("/.well-known/oauth-authorization-server").json()
        assert discovery["issuer"] == ISSUER and discovery["code_challenge_methods_supported"] == ["S256"]
        assert discovery["authorization_response_iss_parameter_supported"]
        assert browser.get(discovery["jwks_uri"]).json()["keys"][0]["alg"] == "RS256"

        params = {
            "response_type": "code", "client_id": CLIENT_ID, "redirect_uri": CALLBACK,
            "scope": "foodcall", "state": state, "resource": RESOURCE,
            "code_challenge": challenge, "code_challenge_method": "S256",
        }
        invalid_redirect = browser.get(discovery["authorization_endpoint"], params={**params, "redirect_uri": "https://example.com"})
        assert invalid_redirect.status_code == 400 and "location" not in invalid_redirect.headers
        wrong_resource = browser.get(discovery["authorization_endpoint"], params={**params, "resource": "https://example.com"})
        wrong_query = parse_qs(urlsplit(wrong_resource.headers["location"]).query)
        assert wrong_query["iss"] == [ISSUER] and wrong_query["error"] == ["invalid_request"]

        authorize = browser.get(discovery["authorization_endpoint"], params=params)
        assert authorize.status_code == 302
        consent_url = authorize.headers["location"]
        form_id = parse_qs(urlsplit(consent_url).query)["request"][0]
        consent = browser.get(consent_url)
        assert consent.status_code == 200
        assert "httponly" in consent.headers["set-cookie"].lower()
        approval = {"request": form_id, "decision": "allow", "owner_code": owner_code}
        origin = {"Origin": ISSUER}
        for untrusted_origin in ({}, {"Origin": "null"}, {"Origin": "https://example.com"}):
            assert browser.post("/oauth/consent", headers=untrusted_origin, data=approval).status_code == 403
        assert httpx.post(ISSUER + "/oauth/consent", headers=origin, data=approval, trust_env=False).status_code == 400
        wrong_form = browser.post("/oauth/consent", headers=origin, data={**approval, "request": "wrong"})
        assert wrong_form.status_code == 400
        wrong_code = browser.post("/oauth/consent", headers=origin, data={**approval, "owner_code": "wrong"})
        assert wrong_code.status_code == 403
        result = browser.post("/oauth/consent", headers=origin, data=approval)
        assert result.status_code == 303
        redirect = result.headers["location"]
        returned = parse_qs(urlsplit(redirect).query)
        assert redirect.partition("?")[0] == CALLBACK and returned["state"] == [state] and returned["iss"] == [ISSUER]

        exchange = {
            "grant_type": "authorization_code", "client_id": CLIENT_ID, "redirect_uri": CALLBACK,
            "resource": RESOURCE, "code": returned["code"][0], "code_verifier": verifier,
        }
        assert browser.post(discovery["token_endpoint"], data={**exchange, "resource": "https://example.com"}).status_code == 400
        invalid = browser.post(discovery["token_endpoint"], data={**exchange, "code_verifier": secrets.token_urlsafe(48)})
        assert invalid.status_code == 400 and invalid.json()["error"] == "invalid_grant"
        valid = browser.post(discovery["token_endpoint"], data=exchange)
        assert valid.status_code == 200
        access = valid.json()
        assert access["token_type"].lower() == "bearer" and access["scope"] == "foodcall"
        replay = browser.post(discovery["token_endpoint"], data=exchange)
        assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"
        for path in ("/voice/dummy/initial", "/status/dummy"):
            assert browser.post(path).status_code == 403

    print("PASS: HTTPS OAuth discovery, owner consent, PKCE S256, issuer binding, JWT and replay protection.", flush=True)
    subprocess.run(
        [sys.executable, str(Path(__file__).with_name("smoke_mcp.py"))],
        env={**os.environ, "MCP_URL": RESOURCE, "MCP_TOKEN": access["access_token"]},
        check=True,
    )


if __name__ == "__main__":
    main()
