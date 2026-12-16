#!/usr/bin/env python3
import os
import sys
from contextlib import contextmanager

sys.path.append("/code/hoja_dog_integrated/bot/src")

import linet


@contextmanager
def temporary_env(**values):
    original = {key: os.environ.get(key) for key in values}
    try:
        for key, value in values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = str(value)
        yield
    finally:
        for key, value in original.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def message_text(message):
    chunks = []

    def walk(value):
        if isinstance(value, dict):
            rich_contents = value.get("contents")
            if value.get("type") == "text" and isinstance(rich_contents, list):
                chunks.append(
                    "".join(
                        str(span.get("text", ""))
                        for span in rich_contents
                        if isinstance(span, dict) and span.get("type") == "span"
                    )
                )
                return
            if isinstance(value.get("text"), str):
                chunks.append(value["text"])
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    payload = message.as_json_dict() if hasattr(message, "as_json_dict") else {}
    walk(payload)
    return "\n".join(chunks) or getattr(message, "text", "")


def message_nodes(message):
    nodes = []

    def walk(value):
        if isinstance(value, dict):
            nodes.append(value)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    payload = message.as_json_dict() if hasattr(message, "as_json_dict") else {}
    walk(payload)
    return nodes


def test_review_warning_shown_for_any_bad_review():
    with temporary_env(HOJA_SUPER_BAD_WARNING_SCORE=None, HOJA_SUPER_BAD_WARNING_MIN_COUNT=None):
        reply = linet._build_super_bad_reply(
            {
                "google_super_bad_review": "服務很慢，現場等候時間偏長。",
                "google_super_bad_score": 5,
                "google_super_bad_count": 1,
                "google_super_bad_category": "severe_service",
            }
        )
    text = message_text(reply)
    assert isinstance(reply, linet.FlexSendMessage)
    assert "差評警告" in text
    assert "貪吃狗幫你檢查了一下評價，發現...." in text
    assert "重點差評" in text
    assert "服務很慢，現場等候時間偏長。" in text
    assert "汪！" not in text


def test_review_warning_uses_regular_bad_review_when_super_bad_is_missing():
    reply = linet._build_super_bad_reply(
        {
            "google_bad_review": "尖峰時段等很久，餐點送錯一次。",
            "google_super_bad_score": 0,
            "google_super_bad_count": 0,
        }
    )
    text = message_text(reply)
    assert isinstance(reply, linet.FlexSendMessage)
    assert "差評警告" in text
    assert "尖峰時段等很久，餐點送錯一次。" in text
    assert "汪！" not in text


def test_review_warning_frames_review_sentences_and_bolds_risk_terms():
    review = (
        "被吹捧太高的熱炒店家，不會回訪，極度失望；食物完全沒呈現出各自的美味就算了，"
        "連唯一比起街邊店家有優勢的裝潢跟環境也雜物擺放一堆，論好吃不好吃、論氛圍也普普。\n\n"
        "寧願到沒有過多裝潢、沒有冷氣的街邊熱炒店，隨便一道相同食材的菜色都大勝這邊的口感及美味；"
        "連推薦的菜色惹娘燒蛋、百花油條都超級失望，入口只剩下鹹味一點都不下飯也不好吃！\n\n"
        "每一道菜就是把所有食材放在一起用熟的狀態，完全沒有任何香氣，吃起來完全沒有層次，"
        "所有調味跟食材都沒有融合，只是剛好一起放進嘴巴裡的感覺。\n\n"
        "蠻糟糕的一餐，第二顆星給滷肉飯，但單評分「冠軍滷肉飯」這個項目的話也只有3.5/5的分數而已，"
        "也一堆更好吃的滷肉飯。"
    )
    reply = linet._build_super_bad_reply(
        {
            "店家名稱": "有有1969",
            "Google星等": "4.4",
            "google_bad_review": review,
            "gmap_link": "https://maps.google.com/?cid=123",
        }
    )

    text = message_text(reply)
    framed_boxes = [
        node
        for node in message_nodes(reply)
        if node.get("type") == "box" and node.get("borderWidth") == "1px"
    ]
    bold_spans = [
        node.get("text", "")
        for node in message_nodes(reply)
        if node.get("type") == "span" and node.get("weight") == "bold"
    ]

    assert len(framed_boxes) == 4
    assert text.count("📣") == 4
    assert "極度失望" in "".join(bold_spans)
    assert "只剩下鹹味" in "".join(bold_spans)
    assert "沒有層次" in "".join(bold_spans)
    assert "3.5/5" in "".join(bold_spans)
    assert "汪！" not in text
    assert "出現警告不代表餐廳不好，但建議您參考一下評價再動" in text


def test_review_warning_flex_attributes_store_and_links_to_google_maps():
    reply = linet._build_super_bad_reply(
        {
            "店家名稱": "有有1969",
            "Google星等": "4.4",
            "google_bad_review": "餐點太鹹，吃起來沒有層次。",
            "gmap_link": "https://maps.google.com/?cid=123",
        }
    )

    text = message_text(reply)
    uri_actions = [
        node["action"]
        for node in message_nodes(reply)
        if isinstance(node.get("action"), dict) and node["action"].get("type") == "uri"
    ]

    assert isinstance(reply, linet.FlexSendMessage)
    assert "有有1969 · Google 4.4" in text
    assert "貪吃狗幫你檢查了一下評價，發現...." in text
    assert any(action.get("label") == "查看 Google 最新評論" for action in uri_actions)
    assert any(action.get("uri") == "https://maps.google.com/?cid=123" for action in uri_actions)


def test_review_warning_hidden_without_bad_review():
    reply = linet._build_super_bad_reply(
        {
            "google_super_bad_review": "不知道",
            "google_bad_review": "",
            "google_super_bad_score": 9,
            "google_super_bad_count": 2,
        }
    )
    assert reply is None


def test_review_warning_hidden_above_three_without_review_text():
    with temporary_env(HOJA_BAD_REVIEW_WARNING_RATING=None):
        reply = linet._build_super_bad_reply(
            {
                "Google星等": "4.2",
                "google_bad_review": "",
                "google_super_bad_review": "",
                "店家名稱": "亞廬義大利窯烤",
            }
        )

    assert reply is None


def test_review_warning_shown_at_three_without_review_text():
    with temporary_env(HOJA_BAD_REVIEW_WARNING_RATING=None):
        reply = linet._build_super_bad_reply(
            {
                "Google星等": "3.0",
                "google_bad_review": "",
                "google_super_bad_review": "",
                "店家名稱": "低評分餐廳",
            }
        )

    text = message_text(reply)
    assert isinstance(reply, linet.FlexSendMessage)
    assert "評價警告" in text
    assert "低評分餐廳 · Google 3" in text
    assert "Google 星等偏低，建議先查看近期評論。" in text
    assert "汪！" not in text


def test_super_bad_reply_compacts_risk_details_when_available():
    with temporary_env(HOJA_SUPER_BAD_WARNING_SCORE=None, HOJA_SUPER_BAD_WARNING_MIN_COUNT=None):
        reply = linet._build_super_bad_reply(
            {
                "google_super_bad_review": "餐具不乾淨，反映後店員態度也不好。",
                "google_super_bad_reason": "明確衛生與服務風險",
                "google_super_bad_category": "hygiene",
                "google_super_bad_score": 8,
                "google_super_bad_count": 2,
            }
        )
    text = message_text(reply)
    assert isinstance(reply, linet.FlexSendMessage)
    assert "差評警告" in text
    assert "貪吃狗幫你檢查了一下評價，發現...." in text
    assert "餐具不乾淨，反映後店員態度也不好。" in text
    assert "不乾淨" in "".join(
        node.get("text", "")
        for node in message_nodes(reply)
        if node.get("type") == "span" and node.get("weight") == "bold"
    )
    assert "明確衛生與服務風險" not in text


def test_review_warning_ignores_env_threshold_for_visibility():
    with temporary_env(HOJA_SUPER_BAD_WARNING_SCORE="9", HOJA_SUPER_BAD_WARNING_MIN_COUNT="1"):
        reply = linet._build_super_bad_reply(
            {
                "google_super_bad_review": "餐具不乾淨，反映後店員態度也不好。",
                "google_super_bad_category": "hygiene",
                "google_super_bad_score": 8,
                "google_super_bad_count": 2,
            }
        )
    assert reply is not None


def test_review_suspicion_formula_flags_generic_five_star_burst():
    reviews = []
    for idx in range(12):
        reviews.append(
            {
                "rating": 5,
                "text": "餐點美味，服務親切，值得推薦",
                "time": "2026-07-10",
            }
        )
    for idx in range(12):
        reviews.append(
            {
                "rating": 5,
                "text": "環境舒適，餐點美味，值得推薦",
                "time": "2026-07-11",
            }
        )
    for idx in range(8):
        reviews.append(
            {
                "rating": 5,
                "text": "服務很好，食物好吃，下次再來",
                "time": "2026-07-12",
            }
        )
    result = linet._calculate_review_suspicion(reviews)
    assert result["score"] >= 4
    assert any("短時間" in reason for reason in result["reasons"])
    assert any("空泛" in reason for reason in result["reasons"])


def test_review_warning_includes_suspicion_when_reviews_are_suspicious():
    suspicious_reviews = [
        {"rating": 5, "text": "餐點美味，服務親切，值得推薦", "time": "2026-07-10"}
        for _ in range(18)
    ] + [
        {"rating": 5, "text": "環境舒適，餐點美味，值得推薦", "time": "2026-07-11"}
        for _ in range(18)
    ]
    reply = linet._build_super_bad_reply(
        {
            "google_bad_review": "近期有人提到候位時間偏長。",
            "google_review_rows": suspicious_reviews,
        }
    )
    text = message_text(reply)
    assert "洗評疑慮" in text
    assert "評論異常不等於造假" in text


def test_merge_conclusion_carries_review_suspicion_fields():
    row = {
        "評語": "原始食記",
        "推薦餐點": "牛肉麵",
    }
    linet._merge_conclusion_with_google(
        row,
        {
            "rating": "4.9",
            "good_review": "服務親切",
            "bad_review": "近期有人提到候位時間偏長。",
            "review_suspicion_score": 5,
            "review_suspicion_level": "值得深入查",
            "review_suspicion_reasons": ["短時間出現大量五星評論"],
        },
    )
    assert row["google_review_suspicion_score"] == 5
    assert row["google_review_suspicion_level"] == "值得深入查"
    assert row["google_review_suspicion_reasons"] == ["短時間出現大量五星評論"]


def test_google_maps_handler_does_not_warn_above_three_without_review_text():
    original_geo_manager = linet.GeoManager
    original_log = linet._log_hoja_event
    original_thread = linet.threading.Thread

    class FakeGeoManager:
        def get_restaurant_from_google_map_link(self, msg, strategy="robust", attach_super_bad=True):
            return {
                "shop_name": "亞廬義大利窯烤",
                "google_address": "台北市大安區基隆路二段270號2樓",
                "rating": "4.2",
                "good_review": "水果和烤肉選擇不少。",
                "bad_review": "不知道",
                "reservation_info": "電話: 0227351526",
                "latitude": "25.0221397",
                "longitude": "121.549751",
                "gmap_link": "https://maps.example.com/arrow",
            }

    class NoopThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

    try:
        linet.GeoManager = FakeGeoManager
        linet._log_hoja_event = lambda *args, **kwargs: None
        linet.threading.Thread = NoopThread
        with temporary_env(HOJA_GOOGLE_REVIEWS_SCRAPER_DIR="/tmp/fake-scraper", HOJA_SUPER_BAD_ENABLED="1"):
            reply = linet._handle_social_post(
                "https://maps.app.goo.gl/tgHxf7J4vwzMojCv8",
                "test-user",
                lambda msg: ("google_maps", "Google Maps URL"),
                "Google Maps",
            )
    finally:
        linet.GeoManager = original_geo_manager
        linet._log_hoja_event = original_log
        linet.threading.Thread = original_thread

    with temporary_env(HOJA_BAD_REVIEW_WARNING_RATING=None):
        warning = linet._build_super_bad_reply(reply)
    assert warning is None


def test_google_maps_handler_defers_deep_review_scan():
    original_geo_manager = linet.GeoManager
    original_log = linet._log_hoja_event
    original_thread = linet.threading.Thread
    calls = []

    class FakeGeoManager:
        def get_restaurant_from_google_map_link(self, msg, strategy="robust", attach_super_bad=True):
            calls.append(attach_super_bad)
            return {
                "shop_name": "亞廬義大利窯烤",
                "google_address": "台北市大安區基隆路二段270號2樓",
                "rating": "4.2",
                "good_review": "水果和烤肉選擇不少。",
                "bad_review": "不知道",
                "reservation_info": "電話: 0227351526",
                "latitude": "25.0221397",
                "longitude": "121.549751",
                "gmap_link": "https://maps.example.com/arrow",
            }

    class NoopThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

    try:
        linet.GeoManager = FakeGeoManager
        linet._log_hoja_event = lambda *args, **kwargs: None
        linet.threading.Thread = NoopThread
        with temporary_env(HOJA_GOOGLE_REVIEWS_SCRAPER_DIR="/tmp/fake-scraper", HOJA_SUPER_BAD_ENABLED="1"):
            reply = linet._handle_social_post(
                "https://maps.app.goo.gl/tgHxf7J4vwzMojCv8",
                "test-user",
                lambda msg: ("google_maps", "Google Maps URL"),
                "Google Maps",
            )
    finally:
        linet.GeoManager = original_geo_manager
        linet._log_hoja_event = original_log
        linet.threading.Thread = original_thread

    assert calls == [False]
    assert reply["super_bad_pending"] is True
    assert reply["super_bad_target"] == "https://maps.app.goo.gl/tgHxf7J4vwzMojCv8"


def test_background_deep_review_scan_pushes_warning():
    original_geo_manager = linet.GeoManager
    pushes = []

    class FakeGeoManager:
        def get_restaurant_from_google_map_link(self, msg, strategy="robust", attach_super_bad=True):
            assert attach_super_bad is True
            return {
                "shop_name": "亞廬義大利窯烤",
                "google_address": "台北市大安區基隆路二段270號2樓",
                "rating": "4.2",
                "bad_review": "候位久，補餐慢。",
                "super_bad_review": "多年沒來了，1500 這種價位非常失望，補餐非常慢。",
                "super_bad_reason": "低星評論提到補餐慢且價格不符期待。",
                "super_bad_category": "food",
                "super_bad_score": 7,
                "super_bad_count": 1,
            }

    class FakeLineBotApi:
        def push_message(self, target, message):
            pushes.append((target, message))

    try:
        linet.GeoManager = FakeGeoManager
        linet._push_async_super_bad_warning(
            FakeLineBotApi(),
            "line-target",
            {
                "super_bad_target": "https://maps.app.goo.gl/tgHxf7J4vwzMojCv8",
                "shop_name": "亞廬義大利窯烤",
                "Google星等": "4.2",
            },
        )
    finally:
        linet.GeoManager = original_geo_manager

    assert len(pushes) == 1
    assert pushes[0][0] == "line-target"
    assert "差評警告" in message_text(pushes[0][1])
    assert "亞廬義大利窯烤 · Google 4.2" in message_text(pushes[0][1])
    assert "補餐非常慢" in message_text(pushes[0][1])
    assert "汪！" not in message_text(pushes[0][1])


def test_background_ordinary_bad_review_does_not_push_warning():
    original_geo_manager = linet.GeoManager
    pushes = []

    class FakeGeoManager:
        def get_restaurant_from_google_map_link(self, msg, strategy="robust", attach_super_bad=True):
            assert attach_super_bad is True
            return {
                "shop_name": "有有1969",
                "rating": "4.4",
                "bad_review": "餐點太鹹，吃起來沒有層次。",
                "super_bad_review": "",
                "review_suspicion_score": 0,
            }

    class FakeLineBotApi:
        def push_message(self, target, message):
            pushes.append((target, message))

    try:
        linet.GeoManager = FakeGeoManager
        linet._push_async_super_bad_warning(
            FakeLineBotApi(),
            "line-target",
            {
                "super_bad_target": "https://maps.app.goo.gl/example",
                "shop_name": "有有1969",
                "Google星等": "4.4",
                "google_bad_review": "餐點太鹹，吃起來沒有層次。",
            },
        )
    finally:
        linet.GeoManager = original_geo_manager

    assert pushes == []


def test_background_review_washing_suspicion_pushes_attributed_flex():
    original_geo_manager = linet.GeoManager
    pushes = []

    class FakeGeoManager:
        def get_restaurant_from_google_map_link(self, msg, strategy="robust", attach_super_bad=True):
            assert attach_super_bad is True
            return {
                "shop_name": "有有1969",
                "rating": "4.4",
                "bad_review": "近期有人提到候位時間偏長。",
                "super_bad_review": "",
                "review_suspicion_score": 3,
                "review_suspicion_level": "輕度疑慮",
                "review_suspicion_reasons": ["短時間出現大量五星評論"],
            }

    class FakeLineBotApi:
        def push_message(self, target, message):
            pushes.append((target, message))

    try:
        linet.GeoManager = FakeGeoManager
        linet._push_async_super_bad_warning(
            FakeLineBotApi(),
            "line-target",
            {
                "super_bad_target": "https://maps.app.goo.gl/example",
                "shop_name": "有有1969",
                "Google星等": "4.4",
            },
        )
    finally:
        linet.GeoManager = original_geo_manager

    assert len(pushes) == 1
    assert isinstance(pushes[0][1], linet.FlexSendMessage)
    assert "有有1969 · Google 4.4" in message_text(pushes[0][1])
    assert "洗評疑慮 3/10" in message_text(pushes[0][1])


def main():
    tests = [
        test_review_warning_shown_for_any_bad_review,
        test_review_warning_uses_regular_bad_review_when_super_bad_is_missing,
        test_review_warning_frames_review_sentences_and_bolds_risk_terms,
        test_review_warning_flex_attributes_store_and_links_to_google_maps,
        test_review_warning_hidden_without_bad_review,
        test_review_warning_shown_for_low_google_rating_without_review_text,
        test_super_bad_reply_compacts_risk_details_when_available,
        test_review_warning_ignores_env_threshold_for_visibility,
        test_review_suspicion_formula_flags_generic_five_star_burst,
        test_review_warning_includes_suspicion_when_reviews_are_suspicious,
        test_merge_conclusion_carries_review_suspicion_fields,
        test_google_maps_handler_returns_rating_needed_for_warning,
        test_google_maps_handler_defers_deep_review_scan,
        test_background_deep_review_scan_pushes_warning,
        test_background_ordinary_bad_review_does_not_push_warning,
        test_background_review_washing_suspicion_pushes_attributed_flex,
    ]
    for test in tests:
        test()
    print("RESULT=PASS: bad-review LINE warning and review-suspicion formula")


if __name__ == "__main__":
    main()
