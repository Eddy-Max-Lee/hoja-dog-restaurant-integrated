"""Parking map opened from a LINE carousel card by coordinates.

A carousel card may show a place nobody has saved yet, and in groups every
member taps the same link, so the page cannot depend on a notebook row or a
LINE user id baked into the URL.
"""

import os
import sys
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from web.main import app

USER_ID = "U00000000000000000000000000000000"
PLACE = {"lat": "24.6735188", "lng": "121.7750845", "name": "村却國際溫泉酒店", "address": "265宜蘭縣羅東鎮站東路190號"}
LOTS = [{"id": "osm-way-1", "name": "嘟嘟房", "lat": 24.6742, "lng": 121.7738, "distance": 146.8}]


@pytest.fixture
def client():
    with patch("web.main._get_db_connection", return_value=MagicMock()):
        yield app.test_client()


@pytest.fixture
def logged_in():
    with patch("web.main._current_user_id", return_value=USER_ID):
        yield


def test_page_requires_line_login_and_comes_back_to_the_same_map(client):
    with patch("web.main._current_user_id", return_value=""):
        response = client.get("/u/parking", query_string=PLACE)

    assert response.status_code == 302
    next_url = parse_qs(urlparse(response.headers["Location"]).query)["next"][0]
    assert next_url.startswith("/u/parking?")
    assert parse_qs(urlparse(next_url).query)["name"] == [PLACE["name"]]


def test_unsaved_place_renders_the_parking_map_in_coordinate_mode(client, logged_in):
    response = client.get("/u/parking", query_string=PLACE)

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "村却國際溫泉酒店 附近停車" in html
    assert '"lat": 24.6735188' in html or "24.6735188" in html
    assert "/u/parking/lots?" in html
    assert 'id="parkingProgress"' in html


def test_saved_place_redirects_to_its_cached_parking_page(client, logged_in):
    notebook = {"notebook_id": f"personal:{USER_ID}", "source_table_name": "t"}
    with patch("web.main._resolve_notebook", return_value=notebook), patch(
        "web.main._fetch_location_detail_for_notebook", return_value={"locationId": "loc-1"}
    ):
        response = client.get(
            "/u/parking", query_string={**PLACE, "location_id": "loc-1", "notebook_id": notebook["notebook_id"]}
        )

    assert response.status_code == 302
    location = urlparse(response.headers["Location"])
    assert location.path == f"/u/{USER_ID}/restaurants/loc-1/parking"
    assert parse_qs(location.query)["notebook_id"] == [notebook["notebook_id"]]


def test_group_member_without_the_place_still_gets_the_coordinate_map(client, logged_in):
    with patch("web.main._resolve_notebook", return_value={"notebook_id": "group:g", "source_table_name": "t"}), patch(
        "web.main._fetch_location_detail_for_notebook", return_value=None
    ):
        response = client.get("/u/parking", query_string={**PLACE, "location_id": "loc-1", "notebook_id": "group:g"})

    assert response.status_code == 200
    assert "附近停車" in response.get_data(as_text=True)


@pytest.mark.parametrize("bad", [{"lat": "abc", "lng": "121"}, {"lat": "95", "lng": "121"}, {"lng": "121"}])
def test_invalid_coordinates_are_rejected(client, logged_in, bad):
    assert client.get("/u/parking", query_string=bad).status_code == 400
    assert client.get("/u/parking/lots", query_string=bad).status_code == 400


def test_lots_endpoint_returns_nearby_parking_for_coordinates(client, logged_in):
    with patch("web.main.fetch_nearby_parking_lots", return_value=LOTS) as fetch:
        response = client.get("/u/parking/lots", query_string={"lat": PLACE["lat"], "lng": PLACE["lng"]})

    assert response.status_code == 200
    assert response.get_json() == {"ok": True, "lots": LOTS}
    fetch.assert_called_once_with(24.6735188, 121.7750845, radius=500, mode="all")


def test_lots_endpoint_requires_login(client):
    with patch("web.main._current_user_id", return_value=""):
        assert client.get("/u/parking/lots", query_string={"lat": "24", "lng": "121"}).status_code == 401


def test_lots_endpoint_reports_provider_failure(client, logged_in):
    with patch("web.main.fetch_nearby_parking_lots", side_effect=RuntimeError("overpass down")):
        response = client.get("/u/parking/lots", query_string={"lat": "24", "lng": "121"})

    assert response.status_code == 502
    assert response.get_json()["ok"] is False


def test_parking_page_auto_searches_with_a_progress_bar_when_nothing_is_cached():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "restaurant_parking.html")
    with open(path, encoding="utf-8") as handle:
        template = handle.read()

    assert 'id="parkingProgress"' in template
    assert "LOTS_URL" in template
    assert "if (!HAS_CACHE) refreshParkingCache();" in template


def _parking_template():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "restaurant_parking.html")
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def test_parking_page_is_a_full_screen_map_with_a_navigation_call_to_action():
    template = _parking_template()

    assert 'id="navCta"' in template and "點此導航至停車場入口" in template
    assert 'id="locateBtn"' in template
    # OSM has no live availability; the card must say so rather than imply it.
    assert "暫無即時車位資訊" in template
    assert "inset: 0;" in template.split("#map {", 1)[1].split("}", 1)[0]


def test_pins_only_claim_what_osm_knows_about_fees():
    template = _parking_template()
    fee_state = template.split("function feeState(tags) {", 1)[1].split("\n        }\n", 1)[0]

    assert 'pin: "免"' in fee_state
    assert 'pin: "P", text: "收費方式未提供"' in fee_state


def test_side_panel_layout_query_matches_between_css_and_js():
    # Scroll-to-select is disabled when JS thinks the side panel is showing;
    # if the two queries drift apart the vertical list would hijack the map.
    template = _parking_template()
    js_query = template.split('SIDE_LAYOUT_QUERY = window.matchMedia("', 1)[1].split('"', 1)[0]

    assert f"@media {js_query} {{" in template
