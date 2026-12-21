"""LINE OAuth state must survive embedded-browser redirect chains
where the session cookie is not sent back (Invalid LINE OAuth state)."""

import os
import sys
import time
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from web import main
from web.main import app


def test_state_round_trip_preserves_next():
    state = main._build_line_oauth_state({"next": "/oauth/consent?request=abc", "via": ""})
    payload = main._parse_line_oauth_state(state)
    assert payload["next"] == "/oauth/consent?request=abc"
    assert payload["nonce"]


def test_tampered_state_rejected():
    state = main._build_line_oauth_state({"next": "/oauth/consent"})
    assert main._parse_line_oauth_state(state[:-2] + "xx") is None
    assert main._parse_line_oauth_state("random-state") is None


def test_expired_state_rejected(monkeypatch):
    state = main._build_line_oauth_state({"next": "/oauth/consent"})
    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + main.LINE_OAUTH_STATE_MAX_AGE + 60)
    assert main._parse_line_oauth_state(state) is None


def test_session_cookie_allows_cross_site_embedded_flow():
    assert app.config["SESSION_COOKIE_SAMESITE"] == "None"
    assert app.config["SESSION_COOKIE_SECURE"] is True


def test_callback_accepts_signed_state_without_session_cookie(monkeypatch):
    monkeypatch.setenv("LINE_LOGIN_CHANNEL_ID", "1234567890")
    monkeypatch.setenv("LINE_LOGIN_CHANNEL_SECRET", "test-secret")
    state = main._build_line_oauth_state({"next": "/oauth/consent?request=abc"})
    token_resp = MagicMock(status_code=200)
    token_resp.json.return_value = {"access_token": "tok"}
    profile_resp = MagicMock(status_code=200)
    profile_resp.json.return_value = {"userId": "U00000000000000000000000000000000", "displayName": "T"}
    client = app.test_client()  # no session cookie at all
    with patch("web.main.requests.post", return_value=token_resp), \
         patch("web.main.requests.get", return_value=profile_resp), \
         patch("web.main._get_db_connection", return_value=MagicMock()), \
         patch("web.main._get_current_notebook_id_for_user", return_value="personal:x"):
        resp = client.get("/u/redirect/callback", query_string={"code": "c", "state": state})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/oauth/consent?request=abc")


def test_callback_rejects_forged_state():
    client = app.test_client()
    resp = client.get("/u/redirect/callback", query_string={"code": "c", "state": "forged"})
    assert resp.status_code == 400
