import pytest

import web.main as main


class RecordingCursor:
    def __init__(self, calls):
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query, params=None):
        self.calls.append((query, params))


class RecordingConnection:
    def __init__(self):
        self.calls = []
        self.commits = 0

    def cursor(self, *args, **kwargs):
        return RecordingCursor(self.calls)

    def commit(self):
        self.commits += 1


class FakeGeo:
    def __init__(self, detail, meta, opening):
        self.detail = detail
        self.meta = meta
        self.opening = opening

    def _places_new_details(self, place_id):
        assert place_id == "place-123"
        return self.detail

    def _result_from_places_detail(self, detail):
        assert detail is self.detail
        return self.meta

    def _normalize_opening_hours_detail(self, detail):
        assert detail is self.detail
        return self.opening


class FakePlacesResponse:
    ok = True
    status_code = 200
    text = ""

    def __init__(self, places):
        self._places = places

    def json(self):
        return {"places": self._places}


@pytest.fixture
def google_payload():
    detail = {
        "userRatingCount": 161,
        "websiteUri": "https://example.com/reserve",
    }
    meta = {
        "shop_name": "魷魚魚酥羹麵 牛肉麵 黑白切",
        "google_address": "台北市南港區舊莊街一段3巷4號",
        "latitude": "25.039",
        "longitude": "121.618",
        "gmap_link": "https://maps.google.com/?cid=123",
        "rating": "3.9",
        "good_review": "羹麵份量足",
        "bad_review": "尖峰時段等候較久",
        "reservation_info": "電話: 02-12345678；官網: https://example.com/reserve",
        "google_gemini_summary": "在地麵食與黑白切小店。",
        "google_gemini_summary_source": "reviewSummary",
        "google_gemini_disclosure": "由 Google 評論摘要產生",
    }
    opening_raw = {"weekdayDescriptions": ["星期一: 08:30–18:30"]}
    opening_structured = {
        "periods": [{"open": {"day": 1, "hour": 8, "minute": 30}, "close": {"day": 1, "hour": 18, "minute": 30}}],
        "utc_offset_minutes": 480,
    }
    return detail, meta, (opening_raw, opening_structured, "星期一 08:30–18:30")


def test_build_google_map_import_updates_matches_recorder_fields(google_payload):
    detail, meta, (opening_raw, opening_structured, opening_text) = google_payload

    updates, json_updates = main._build_google_map_import_updates(
        detail=detail,
        meta=meta,
        opening_raw=opening_raw,
        opening_structured=opening_structured,
        opening_text=opening_text,
        source_url="https://www.google.com/maps/search/?api=1&query=test",
    )

    assert updates == {
        "shop_name": "魷魚魚酥羹麵 牛肉麵 黑白切",
        "address": "台北市南港區舊莊街一段3巷4號",
        "conclusion": "Google 評分 3.9 星；常見好評提到羹麵份量足，需要留意尖峰時段等候較久。",
        "contact": "電話: 02-12345678；官網: https://example.com/reserve",
        "latitude": "25.039",
        "longtitude": "121.618",
        "post_url": "https://www.google.com/maps/search/?api=1&query=test",
        "post_author": "google_maps",
        "gmap_link": "https://maps.google.com/?cid=123",
        "google_rating": 3.9,
        "google_review": "在地麵食與黑白切小店。",
        "user_review": "Google Maps 店家資訊整理",
        "google_good_review": "羹麵份量足",
        "google_bad_review": "尖峰時段等候較久",
        "booking_url": "https://example.com/reserve",
        "promo_summary": "",
        "google_rating_count": 161,
        "opening_hours_text": "星期一 08:30–18:30",
    }
    assert json_updates["opening_hours_raw"] == opening_raw
    assert json_updates["opening_hours_structured"] == opening_structured
    assert json_updates["detail_json"] == {
        "google_gemini_summary": "在地麵食與黑白切小店。",
        "google_gemini_summary_source": "reviewSummary",
        "google_gemini_disclosure": "由 Google 評論摘要產生",
        "source_trace": {
            "google": {"has_rating": True, "has_hours": True, "has_booking": True},
            "post": {"has_user_review": False, "has_recommended_dishes": False, "has_promo_summary": False},
        },
        "opening_hours_raw": opening_raw,
        "opening_hours_structured": opening_structured,
    }


def test_enrichment_updates_original_location_id(monkeypatch, google_payload):
    detail, meta, opening = google_payload
    conn = RecordingConnection()
    monkeypatch.setattr(main, "_resolve_google_place_id_at_point", lambda *args, **kwargs: ("place-123", meta["shop_name"]))
    monkeypatch.setattr(main, "_get_geo_manager", lambda: FakeGeo(detail, meta, opening))

    written = main._enrich_location_with_google(
        conn,
        "u_test",
        "original-osm-location-id",
        "滷肉飯",
        "舊莊街一段3巷",
        expect_lat=25.039,
        expect_lng=121.618,
        notebook_id="",
        source_url="https://www.google.com/maps/search/?api=1&query=test",
    )

    assert len(conn.calls) == 1
    query, params = conn.calls[0]
    assert "UPDATE" in str(query)
    assert "INSERT" not in str(query)
    assert params[-1] == "original-osm-location-id"
    assert "detail_json" in written


def test_missing_google_match_keeps_osm_row_untouched(monkeypatch):
    conn = RecordingConnection()
    monkeypatch.setattr(main, "_resolve_google_place_id_at_point", lambda *args, **kwargs: (None, None))

    with pytest.raises(ValueError, match="no google place"):
        main._enrich_location_with_google(
            conn,
            "u_test",
            "original-osm-location-id",
            "滷肉飯",
            "舊莊街一段3巷",
            expect_lat=25.039,
            expect_lng=121.618,
            notebook_id="",
            source_url="https://www.google.com/maps/search/?api=1&query=test",
        )

    assert conn.calls == []
    assert conn.commits == 0


def test_place_lock_rejects_rectangle_corner_outside_radius(monkeypatch):
    center_lat = 25.0
    center_lng = 121.0
    radius_m = 80.0
    d_lat = radius_m / 111_000.0
    d_lng = radius_m / (111_000.0 * main.math.cos(main.math.radians(center_lat)))
    fake_geo = type("Geo", (), {"google_maps_api_key": "test-key"})()
    response = FakePlacesResponse([
        {
            "id": "nearby-non-food",
            "displayName": {"text": "隔壁洗衣店"},
            "primaryType": "laundry",
            "location": {"latitude": center_lat, "longitude": center_lng},
        },
        {
            "id": "corner-place",
            "displayName": {"text": "錯誤店家"},
            "primaryType": "restaurant",
            "location": {"latitude": center_lat + d_lat, "longitude": center_lng + d_lng},
        }
    ])
    monkeypatch.setattr(main, "_get_geo_manager", lambda: fake_geo)
    monkeypatch.setattr(main.requests, "post", lambda *args, **kwargs: response)

    assert main._resolve_google_place_id_at_point("滷肉飯", center_lat, center_lng, radius_m) == (None, None)


def test_place_lock_prefers_matching_restaurant_name_over_closer_neighbor(monkeypatch):
    center_lat = 25.0
    center_lng = 121.0
    fake_geo = type("Geo", (), {"google_maps_api_key": "test-key"})()
    response = FakePlacesResponse([
        {
            "id": "wrong-neighbor",
            "displayName": {"text": "隔壁牛肉麵"},
            "primaryType": "restaurant",
            "location": {"latitude": center_lat, "longitude": center_lng},
        },
        {
            "id": "requested-place",
            "displayName": {"text": "老張滷肉飯"},
            "primaryType": "restaurant",
            "location": {"latitude": center_lat + 0.0001, "longitude": center_lng},
        },
    ])
    monkeypatch.setattr(main, "_get_geo_manager", lambda: fake_geo)
    monkeypatch.setattr(main.requests, "post", lambda *args, **kwargs: response)

    assert main._resolve_google_place_id_at_point("滷肉飯", center_lat, center_lng) == (
        "requested-place",
        "老張滷肉飯",
    )


def test_place_lock_rejects_unrelated_food_place_without_name_or_address_match(monkeypatch):
    fake_geo = type("Geo", (), {"google_maps_api_key": "test-key"})()
    response = FakePlacesResponse([
        {
            "id": "wrong-neighbor",
            "displayName": {"text": "隔壁牛肉麵"},
            "formattedAddress": "台北市南港區另一條路99號",
            "primaryType": "restaurant",
            "location": {"latitude": 25.0, "longitude": 121.0},
        }
    ])
    monkeypatch.setattr(main, "_get_geo_manager", lambda: fake_geo)
    monkeypatch.setattr(main.requests, "post", lambda *args, **kwargs: response)

    assert main._resolve_google_place_id_at_point(
        "滷肉飯", 25.0, 121.0, address="舊莊街一段3巷"
    ) == (None, None)


def test_place_lock_accepts_formal_name_change_when_address_matches(monkeypatch):
    fake_geo = type("Geo", (), {"google_maps_api_key": "test-key"})()
    response = FakePlacesResponse([
        {
            "id": "formal-google-place",
            "displayName": {"text": "魷魚魚酥羹麵 牛肉麵 黑白切"},
            "formattedAddress": "台北市南港區舊莊街一段3巷4號",
            "primaryType": "restaurant",
            "location": {"latitude": 25.0, "longitude": 121.0},
        }
    ])
    monkeypatch.setattr(main, "_get_geo_manager", lambda: fake_geo)
    monkeypatch.setattr(main.requests, "post", lambda *args, **kwargs: response)

    assert main._resolve_google_place_id_at_point(
        "滷肉飯", 25.0, 121.0, address="舊莊街一段3巷"
    ) == ("formal-google-place", "魷魚魚酥羹麵 牛肉麵 黑白切")


def test_sparse_google_details_materialize_recorder_defaults():
    updates, json_updates = main._build_google_map_import_updates(
        detail={},
        meta={"shop_name": "小吃店", "google_address": "台北市測試路1號"},
        opening_raw=None,
        opening_structured=None,
        opening_text="不知道",
        source_url="https://maps.google.com/test",
    )

    assert updates["contact"] == "不知道"
    assert updates["google_review"] == ""
    assert updates["google_good_review"] == ""
    assert updates["google_bad_review"] == ""
    assert updates["booking_url"] == ""
    assert updates["promo_summary"] == ""
    assert updates["opening_hours_text"] == "不知道"
    assert json_updates["detail_json"]["source_trace"]["google"] == {
        "has_rating": False,
        "has_hours": False,
        "has_booking": False,
    }


def test_notebook_copy_preserves_google_and_user_reviews(monkeypatch):
    conn = RecordingConnection()
    monkeypatch.setattr(main, "_ensure_review_table_columns", lambda *args, **kwargs: None)

    main._copy_notebook_rows(conn, "source_table", "target_table")

    query_text = str(conn.calls[0][0])
    assert "google_review" in query_text
    assert "user_review" in query_text
