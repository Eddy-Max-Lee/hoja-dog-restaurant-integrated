"""Submit the public Mock OAuth form as a browser, then exercise the MCP tools.

Run with Python that has Playwright and Chromium installed. The ChatGPT
callback is intercepted to emulate the OAuth client without a signed-in account.
"""
import base64
import hashlib
from html import escape
import os
from pathlib import Path
import secrets
import subprocess
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.sync_api import sync_playwright

ISSUER = "https://foodcall.panoviz.xyz"
RESOURCE = ISSUER + "/mcp"
CLIENT_ID = "https://chatgpt.com/oauth/client.json"
CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect"
COOKIE = "__Host-foodcall-consent"


def main():
    test_dir = Path(__file__).resolve().parent
    credential = Path(os.environ.get("FOODCALL_OAUTH_OWNER_FILE", "/etc/foodcall-mcp/oauth-owner-code"))
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(24)
    authorize = ISSUER + "/oauth/authorize?" + urlencode({
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": CALLBACK,
        "scope": "foodcall",
        "state": state,
        "resource": RESOURCE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.environ.get("FOODCALL_BROWSER_CHANNEL", "chrome"))
        try:
            page = browser.new_page()
            page.set_default_timeout(10000)
            devtools = page.context.new_cdp_session(page)

            def intercept_chatgpt(event):
                if event["request"]["url"] == "https://chatgpt.com/":
                    body = f'<a href="{escape(authorize)}">Connect FoodCall</a>'
                    content_type = "text/html"
                else:
                    body = "OAuth callback intercepted for test"
                    content_type = "text/plain"
                devtools.send("Fetch.fulfillRequest", {
                    "requestId": event["requestId"],
                    "responseCode": 200,
                    "responseHeaders": [{"name": "Content-Type", "value": content_type}],
                    "body": base64.b64encode(body.encode()).decode(),
                })

            devtools.on("Fetch.requestPaused", intercept_chatgpt)
            devtools.send("Fetch.enable", {
                "patterns": [{"urlPattern": url} for url in ("https://chatgpt.com/", CALLBACK + "*")],
            })
            page.goto("https://chatgpt.com/")
            with page.expect_response(lambda res: res.url.startswith(ISSUER + "/oauth/consent?")) as result:
                page.get_by_role("link", name="Connect FoodCall").click()
            consent = result.value
            assert consent.status == 200
            cookie = next(item for item in page.context.cookies(ISSUER) if item["name"] == COOKIE)
            assert cookie["secure"] and cookie["httpOnly"] and cookie["sameSite"] == "Strict"
            assert cookie["domain"] == urlsplit(ISSUER).hostname and cookie["path"] == "/"
            page.locator('input[name="owner_code"]').fill(credential.read_text().strip())
            with page.expect_response(lambda res: res.url == ISSUER + "/oauth/consent"
                                      and res.request.method == "POST") as result:
                page.get_by_role("button", name="授權", exact=True).click()
            response = result.value
            headers = response.request.all_headers()
            referrer = urlsplit(headers.get("referer", ""))
            referrer_origin = f"{referrer.scheme}://{referrer.netloc}" if referrer.netloc else "(absent)"
            print(f"Browser consent: policy={consent.headers.get('referrer-policy')}, "
                  f"Origin={headers.get('origin', '(absent)')}, Referer origin={referrer_origin}, "
                  f"cookie present={COOKIE + '=' in headers.get('cookie', '')}, HTTP={response.status}", flush=True)
            assert response.status == 303, "OAuth consent form did not redirect to the callback"
            assert headers["origin"] == ISSUER and referrer_origin == ISSUER
            assert COOKIE + "=" in headers["cookie"]
            redirect = response.headers["location"]
            assert redirect.partition("?")[0] == CALLBACK
            returned = parse_qs(urlsplit(redirect).query)
            assert returned["state"] == [state] and returned["iss"] == [ISSUER]
            page.wait_for_url(CALLBACK + "**", timeout=5000)
            assert page.locator("body").inner_text() == "OAuth callback intercepted for test"
            assert all(item["name"] != COOKIE for item in page.context.cookies(ISSUER))
            token = page.request.post(ISSUER + "/oauth/token", form={
                "grant_type": "authorization_code",
                "client_id": CLIENT_ID,
                "redirect_uri": CALLBACK,
                "resource": RESOURCE,
                "code": returned["code"][0],
                "code_verifier": verifier,
            })
            assert token.status == 200
            access_token = token.json()["access_token"]
        finally:
            browser.close()

    subprocess.run(
        [str(test_dir.parent / ".venv/bin/python"), str(test_dir / "smoke_mcp.py")],
        env={**os.environ, "MCP_URL": RESOURCE, "MCP_TOKEN": access_token},
        check=True,
    )


if __name__ == "__main__":
    main()
