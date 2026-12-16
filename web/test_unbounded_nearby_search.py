from pathlib import Path

import web.main as main


class EmptyResponse:
    ok = True
    status_code = 200
    text = ""

    def json(self):
        return []


def test_free_place_selector_keeps_distant_rows_and_sorts_nearest_first():
    rows = [
        {"title": "遠方拉麵", "address": "遠方路1號", "lat": 26.0, "lng": 121.0, "distanceKm": 1.0},
        {"title": "附近拉麵", "address": "附近路1號", "lat": 25.01, "lng": 121.0, "distanceKm": 120.0},
        {"title": "已收藏拉麵", "address": "收藏路1號", "lat": 25.0, "lng": 121.0, "distanceKm": 0.0},
    ]

    selected = main._select_free_place_rows(
        rows,
        {("已收藏拉麵", "收藏路1號")},
        center_lat=25.0,
        center_lng=121.0,
    )

    assert [row["title"] for row in selected] == ["附近拉麵", "遠方拉麵"]
    assert selected[0]["distanceKm"] < selected[1]["distanceKm"]


def test_free_place_selector_keeps_other_branches_with_same_name():
    rows = [
        {"title": "連鎖咖啡", "address": "甲路1號", "lat": 25.0, "lng": 121.0},
        {"title": "連鎖咖啡", "address": "乙路2號", "lat": 25.01, "lng": 121.0},
    ]

    selected = main._select_free_place_rows(
        rows,
        {("連鎖咖啡", "甲路1號")},
        center_lat=25.0,
        center_lng=121.0,
    )

    assert [(row["title"], row["address"]) for row in selected] == [("連鎖咖啡", "乙路2號")]


def test_free_place_cache_key_does_not_depend_on_radius():
    assert main._free_place_cache_key("拉麵", 25.0, 121.0) == "拉麵|25.00|121.00"


def test_nominatim_uses_center_as_bias_without_bounding(monkeypatch):
    captured = {}

    def fake_get(url, *, params, headers, timeout):
        captured.update(params)
        return EmptyResponse()

    monkeypatch.setattr(main.requests, "get", fake_get)

    assert main._search_places_nominatim("拉麵", 25.0, 121.0) == []
    assert captured["bounded"] == 0
    assert "viewbox" in captured


def test_browser_nearby_search_does_not_send_radius():
    source = (Path(__file__).parent / "templates" / "test_v2.html").read_text(encoding="utf-8")
    start = source.index("function requestNearbyFreePlaces(keyword)")
    end = source.index("function renderSearchRecommendList", start)
    function_source = source[start:end]

    assert "radius_km" not in function_source
