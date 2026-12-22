"""LINE OAuth callback requires BOTH a valid signed state AND the
session nonce from the browser that started login (login-CSRF
protection). A lost session must be refused with a restart page,
never completed."""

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


def _mock_line_login(monkeypatch):
    monkeypatch.setenv("LINE_LOGIN_CHANNEL_ID", "1234567890")
    monkeypatch.setenv("LINE_LOGIN_CHANNEL_SECRET", "test-secret")
    token_resp = MagicMock(status_code=200)
    token_resp.json.return_value = {"access_token": "tok"}
    profile_resp = MagicMock(status_code=200)
    profile_resp.json.return_value = {"userId": "U00000000000000000000000000000000", "displayName": "T"}
    return token_resp, profile_resp


def test_callback_rejects_signed_state_without_session_cookie(monkeypatch):
    # Login CSRF: attacker completes LINE auth, victim opens callback.
    # Valid signature but no session nonce -> must NOT log in.
    token_resp, profile_resp = _mock_line_login(monkeypatch)
    state = main._build_line_oauth_state({"next": "/oauth/consent?request=abc"}, nonce="n-attacker")
    client = app.test_client()  # no session cookie at all
    with patch("web.main.requests.post", return_value=token_resp) as post, \
         patch("web.main.requests.get", return_value=profile_resp):
        resp = client.get("/u/redirect/callback", query_string={"code": "c", "state": state})
    assert resp.status_code == 400
    post.assert_not_called()  # code never exchanged
    body = resp.get_data(as_text=True)
    assert "重新登入" in body
    assert "/u/redirect?next=%2Foauth%2Fconsent%3Frequest%3Dabc" in body
    assert "外部瀏覽器" in body


def test_callback_rejects_mismatched_session_nonce(monkeypatch):
    token_resp, profile_resp = _mock_line_login(monkeypatch)
    state = main._build_line_oauth_state({"next": "/oauth/consent"}, nonce="n-real")
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["line_oauth_nonce"] = "n-other-browser"
    with patch("web.main.requests.post", return_value=token_resp) as post:
        resp = client.get("/u/redirect/callback", query_string={"code": "c", "state": state})
    assert resp.status_code == 400
    post.assert_not_called()


def test_callback_accepts_signed_state_with_matching_session_nonce(monkeypatch):
    token_resp, profile_resp = _mock_line_login(monkeypatch)
    state = main._build_line_oauth_state(
        {"next": "/oauth/consent?request=abc"}, nonce="n-match"
    )
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["line_oauth_nonce"] = "n-match"
    with patch("web.main.requests.post", return_value=token_resp), \
         patch("web.main.requests.get", return_value=profile_resp), \
         patch("web.main._get_db_connection", return_value=MagicMock()), \
         patch("web.main._get_current_notebook_id_for_user", return_value="personal:x"):
        resp = client.get("/u/redirect/callback", query_string={"code": "c", "state": state})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/oauth/consent?request=abc")


def test_callback_rejects_forged_state_with_restart_page():
    client = app.test_client()
    resp = client.get("/u/redirect/callback", query_string={"code": "c", "state": "forged"})
    assert resp.status_code == 400
    assert "重新登入" in resp.get_data(as_text=True)
