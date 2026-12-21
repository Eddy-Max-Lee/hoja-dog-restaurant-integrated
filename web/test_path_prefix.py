"""The app must work both at the domain root and under nginx's /platform/foodiedog prefix."""

import os
import sys
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from web import main
from web.main import app

USER_ID = "U00000000000000000000000000000000"
PREFIX = "/platform/foodiedog"
PREFIX_HEADERS = {"X-Forwarded-Prefix": PREFIX, "X-Forwarded-Proto": "https", "Host": "twtools.xyz"}


@pytest.fixture
def client():
    with patch("web.main._get_db_connection", return_value=MagicMock()):
        yield app.test_client()


def test_session_cookie_does_not_collide_with_other_twtools_apps():
    assert app.config["SESSION_COOKIE_NAME"] == "foodiedog_session"


@pytest.mark.parametrize(
    ("headers", "expected"),
    [({}, "/u/polls?notebook_id=group:abc"), (PREFIX_HEADERS, f"{PREFIX}/u/polls?notebook_id=group:abc")],
)
def test_logged_in_next_redirect_follows_the_mount_point(client, headers, expected):
    with patch("web.main._current_user_id", return_value=USER_ID):
        response = client.get(
            "/u/redirect",
            query_string={"next": "/u/polls?notebook_id=group:abc"},
            headers=headers,
        )

    assert response.status_code == 302
    assert response.headers["Location"].endswith(expected)


def test_next_that_already_has_the_prefix_is_not_prefixed_twice(client):
    with patch("web.main._current_user_id", return_value=USER_ID):
        response = client.get(
            "/u/redirect",
            query_string={"next": f"{PREFIX}/u/polls"},
            headers=PREFIX_HEADERS,
        )

    assert urlparse(response.headers["Location"]).path == f"{PREFIX}/u/polls"


def test_line_login_callback_and_stored_next_use_the_prefix(client, monkeypatch):
    monkeypatch.setenv("LINE_LOGIN_CHANNEL_ID", "1234567890")
    monkeypatch.delenv("LINE_LOGIN_REDIRECT_URI", raising=False)
    with patch("web.main._current_user_id", return_value=""):
        response = client.get(
            "/u/redirect",
            query_string={"next": f"/u/{USER_ID}/restaurants/abc"},
            # no Host override, so the session cookie stays readable by the test client
            headers={"X-Forwarded-Prefix": PREFIX, "X-Forwarded-Proto": "https"},
        )

    redirect_uri = parse_qs(urlparse(response.headers["Location"]).query)["redirect_uri"][0]
    assert redirect_uri == f"https://localhost{PREFIX}/u/redirect/callback"
    cookie = client.get_cookie("foodiedog_session")
    sess = app.session_interface.get_signing_serializer(app).loads(cookie.value)
    # next stays app-relative; the prefix is added only when redirecting
    assert sess["line_oauth_next"] == f"/u/{USER_ID}/restaurants/abc"


@pytest.mark.parametrize(("headers", "expected"), [({}, '""'), (PREFIX_HEADERS, f'"{PREFIX}"')])
def test_templates_expose_the_mount_point_to_javascript(client, headers, expected):
    with patch("web.main._current_user_id", return_value=USER_ID):
        response = client.get(f"/u/{USER_ID}/account", headers=headers)

    assert response.status_code == 200
    assert f"window.FD_BASE = {expected};".encode() in response.data


def test_path_builders_prefix_inside_a_mounted_request():
    with app.test_request_context("/u/x", base_url=f"http://localhost{PREFIX}/"):
        assert main._build_user_map_url(USER_ID) == f"{PREFIX}/u/{USER_ID}"
        assert main._build_restaurant_detail_url(USER_ID, "loc1") == f"{PREFIX}/u/{USER_ID}/restaurants/loc1"
    assert main._build_user_map_url(USER_ID) == f"/u/{USER_ID}"


def test_oauth_consent_next_is_not_prefixed(client):
    # 加入 Muse: after LINE login the user returns to the MCP consent page
    # at the site root, not under the web app mount prefix.
    with patch("web.main._current_user_id", return_value=USER_ID):
        response = client.get(
            "/u/redirect",
            query_string={"next": "/oauth/consent?request=req123"},
            headers=PREFIX_HEADERS,
        )
    assert response.status_code == 302
    assert urlparse(response.headers["Location"]).path == "/oauth/consent"


def test_external_next_is_rejected(client):
    with patch("web.main._current_user_id", return_value=USER_ID):
        response = client.get(
            "/u/redirect",
            query_string={"next": "//evil.example/oauth/consent"},
            headers=PREFIX_HEADERS,
        )
    assert "evil.example" not in response.headers["Location"]
