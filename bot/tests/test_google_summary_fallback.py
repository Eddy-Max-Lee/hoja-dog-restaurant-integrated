from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

import linet
import myGeo
import myPostCrawl


def test_place_details_requests_google_gemini_summary_fields(monkeypatch):
    captured = {}

    class FakeResponse:
        ok = True

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "reviewSummary": {
                    "text": {"text": "評論摘要", "languageCode": "zh-TW"},
                    "disclosureText": {"text": "Summarized with Gemini"},
                }
            }

    def fake_get(url, headers, params, timeout):
        captured.update({"url": url, "headers": headers, "params": params, "timeout": timeout})
        return FakeResponse()

    manager = myGeo.GeoManager.__new__(myGeo.GeoManager)
    manager.google_maps_api_key = "test-key"
    monkeypatch.setattr(myGeo.requests, "get", fake_get)

    detail = manager._places_new_details("place-id")

    assert captured["url"] == "https://places.googleapis.com/v1/places/place-id"
    assert captured["timeout"] == 10
    assert "generativeSummary" in captured["headers"]["X-Goog-FieldMask"]
    assert "reviewSummary" in captured["headers"]["X-Goog-FieldMask"]
    assert "priceLevel" in captured["headers"]["X-Goog-FieldMask"]
    assert "parkingOptions" in captured["headers"]["X-Goog-FieldMask"]
    assert "accessibilityOptions" in captured["headers"]["X-Goog-FieldMask"]
    assert "types" in captured["headers"]["X-Goog-FieldMask"]
    assert "primaryType" in captured["headers"]["X-Goog-FieldMask"]
    assert "userRatingCount" in captured["headers"]["X-Goog-FieldMask"]
    assert detail["reviewSummary"]["text"]["text"] == "評論摘要"


def test_places_candidate_preserves_types_and_rating_count():
    manager = myGeo.GeoManager.__new__(myGeo.GeoManager)
    candidate = manager._candidate_from_places_new(
        {
            "id": "place-1",
            "displayName": {"text": "測試餐廳"},
            "formattedAddress": "台北市1號",
            "location": {"latitude": 25.0, "longitude": 121.5},
            "types": ["restaurant", "food"],
            "primaryType": "restaurant",
            "rating": 4.4,
            "userRatingCount": 120,
        }
    )
    assert candidate["types"] == ["restaurant", "food"]
    assert candidate["primary_type"] == "restaurant"
    assert candidate["rating_count"] == 120


def test_deep_review_scan_is_only_deferred_without_google_gemini_summary(monkeypatch):
    monkeypatch.setenv("HOJA_GOOGLE_REVIEWS_SCRAPER_DIR", "/tmp/review-scraper")
    monkeypatch.setenv("HOJA_SUPER_BAD_ENABLED", "1")

    assert linet._should_defer_super_bad_scan({"google_gemini_summary": ""}) is True
    assert linet._should_defer_super_bad_scan({"google_gemini_summary": "Google 的摘要"}) is False


def test_deep_review_is_not_deferred_without_explicit_opt_in(monkeypatch):
    monkeypatch.setenv("HOJA_GOOGLE_REVIEWS_SCRAPER_DIR", "/tmp/review-scraper")
    monkeypatch.delenv("HOJA_SUPER_BAD_ENABLED", raising=False)

    assert linet._should_defer_super_bad_scan({"google_gemini_summary": ""}) is False


def test_google_maps_detail_preserves_google_gemini_summary():
    manager = myGeo.GeoManager.__new__(myGeo.GeoManager)

    result = manager._result_from_places_detail(
        {
            "id": "hotel-place-id",
            "displayName": {"text": "測試餐廳"},
            "primaryType": "hotel",
            "types": ["hotel", "lodging"],
            "reviewSummary": {
                "text": {"text": "Google 評論摘要"},
                "disclosureText": {"text": "Summarized with Gemini"},
            },
        }
    )

    assert result["google_gemini_summary"] == "Google 評論摘要"
    assert result["google_gemini_summary_source"] == "review"
    assert result["place_id"] == "hotel-place-id"
    assert result["primary_type"] == "hotel"
    assert result["types"] == ["hotel", "lodging"]


def test_google_maps_crawler_seed_preserves_complete_google_metadata(monkeypatch):
    map_info = {
        "shop_name": "亞廬義大利窯烤",
        "google_address": "台北市大安區基隆路二段270號2樓",
        "rating": "4.2",
        "google_gemini_summary": "顧客喜歡現切窯烤肉品。",
        "google_gemini_summary_source": "review",
        "google_gemini_disclosure": "摘要由 Gemini 生成",
        "userRatingCount": 321,
        "opening_hours_text": "星期二: 16:30–21:00",
    }

    class FakeGeoManager:
        def get_restaurant_from_google_map_link(self, url, attach_super_bad=False):
            assert attach_super_bad is False
            return dict(map_info)

    monkeypatch.setattr(myPostCrawl, "GeoManager", FakeGeoManager)

    _author, _text, seed = myPostCrawl.PostManager.getGmapPost(
        "https://maps.app.goo.gl/example"
    )

    assert seed["google_meta"] == map_info


def test_google_maps_crawler_summary_reaches_line_text(monkeypatch):
    class FakeGeoManager:
        def get_restaurant_from_google_map_link(self, url, attach_super_bad=False):
            assert attach_super_bad is False
            return {
                "shop_name": "亞廬義大利窯烤",
                "google_address": "台北市大安區基隆路二段270號2樓",
                "gmap_link": "https://maps.example/store",
                "rating": "4.2",
                "good_review": "現切窯烤肉品有特色。",
                "bad_review": "不知道",
                "reservation_info": "不知道",
                "google_gemini_summary": "顧客喜歡現切窯烤肉品與新鮮水果。",
                "google_gemini_summary_source": "review",
                "google_gemini_disclosure": "摘要由 Gemini 生成",
            }

    class NoopThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

    class FakeHugginManager:
        def rewrite_critic_review(self, **kwargs):
            return "現切窯烤肉品有特色。"

        def generate_restaurant_labels(self, *args, **kwargs):
            return ["🥩 肉控"]

    monkeypatch.setattr(myPostCrawl, "GeoManager", FakeGeoManager)
    monkeypatch.setattr(linet, "HugginManager", FakeHugginManager)
    monkeypatch.setattr(linet.threading, "Thread", NoopThread)
    monkeypatch.setattr(linet, "_log_hoja_event", lambda **kwargs: None)

    reply = linet._handle_social_post(
        "https://maps.app.goo.gl/example",
        "line-user",
        myPostCrawl.PostManager.getGmapPost,
        "Google Maps",
    )
    messages = linet._build_restaurant_success_message(
        reply,
        line_user_id="line-user",
    )

    assert reply["restaurant_data"]["google_gemini_summary_source"] == "review"
    assert (
        "🤖 AI 總結\n- 顧客喜歡現切窯烤肉品與新鮮水果。"
        in messages[0].text
    )


def test_social_post_defers_deep_scan_and_returns_background_target(monkeypatch):
    calls = []

    class FakeAI:
        def classify_food_content(self, *args, **kwargs):
            return {"is_food_related": True}

        def extract_restaurant_candidates(self, *args, **kwargs):
            return []

        @staticmethod
        def getGemmniReply(*args, **kwargs):
            return "ok", {"店家名稱": "測試餐廳", "店家地址": "台北市測試路 1 號", "評語": "好吃", "推薦餐點": "麵"}

    class FakeGeo:
        def enrich_restaurant_with_google(self, *args, **kwargs):
            calls.append(kwargs)
            return {
                "shop_name": "測試餐廳",
                "google_address": "台北市測試路 1 號",
                "latitude": "25.0",
                "longitude": "121.5",
                "gmap_link": "https://maps.example/place",
                "rating": "4.2",
                "reservation_info": "不知道",
                "good_review": "",
                "bad_review": "",
                "google_gemini_summary": "",
            }

    monkeypatch.setenv("HOJA_GOOGLE_REVIEWS_SCRAPER_DIR", "/tmp/review-scraper")
    monkeypatch.setenv("HOJA_SUPER_BAD_ENABLED", "1")
    monkeypatch.setattr(linet, "HugginManager", FakeAI)
    monkeypatch.setattr(linet, "GeoManager", FakeGeo)
    monkeypatch.setattr(linet, "_merge_conclusion_with_google", lambda *args: None)
    monkeypatch.setattr(linet, "_attach_google_opening_hours", lambda *args: None)
    monkeypatch.setattr(linet, "_attach_detail_fields", lambda *args: None)
    monkeypatch.setattr(linet, "_build_structured_summary", lambda *_: "主回覆")
    monkeypatch.setattr(linet, "_log_hoja_event", lambda **kwargs: None)
    monkeypatch.setattr(linet, "handle_database_operations", lambda *args, **kwargs: None)

    result = linet._handle_social_post(
        "https://www.instagram.com/reel/example/",
        "line-user",
        lambda _: ("author", "這是測試餐廳，提供美食。"),
        "Instagram",
    )

    assert calls == [
        {
            "shop_name": "測試餐廳",
            "address": "台北市測試路 1 號",
            "strategy": "robust",
            "attach_super_bad": False,
            "match_context": {
                "url": "https://www.instagram.com/reel/example/",
                "author": "author",
                "caption": "這是測試餐廳，提供美食。",
                "shop_name": "測試餐廳",
                "address": "台北市測試路 1 號",
                "dishes": "麵",
                "line_user_id": "line-user",
            },
        }
    ]
    assert result["super_bad_pending"] is True
    assert result["super_bad_target"] == "https://maps.example/place"


def test_async_warning_uses_name_and_address_when_map_link_is_unavailable(monkeypatch):
    calls = []
    pushed = []

    class FakeGeo:
        def enrich_restaurant_with_google(self, **kwargs):
            calls.append(kwargs)
            return {
                "shop_name": "測試餐廳",
                "rating": "4.2",
                "bad_review": "服務很慢",
                "super_bad_review": "服務很慢",
                "super_bad_reason": "服務",
                "super_bad_category": "service",
                "super_bad_score": 7,
                "super_bad_count": 1,
            }

    class FakeLineBot:
        def push_message(self, target, message):
            pushed.append((target, message))

    monkeypatch.setattr(linet, "GeoManager", FakeGeo)

    linet._push_async_super_bad_warning(
        FakeLineBot(),
        "line-user",
        {
            "shop_name": "測試餐廳",
            "店家地址": "台北市測試路 1 號",
            "super_bad_target": "測試餐廳 台北市測試路 1 號",
        },
    )

    assert calls == [
        {
            "shop_name": "測試餐廳",
            "address": "台北市測試路 1 號",
            "strategy": "robust",
            "attach_super_bad": True,
        }
    ]
    assert pushed[0][0] == "line-user"
