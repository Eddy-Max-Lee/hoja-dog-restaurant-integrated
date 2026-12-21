"""Multi-place posts render as a carousel; each card saves or reports one place.

Fixtures mirror the 2026-10-29 Instagram reel (hotel + museum + rooftop bar).
"""

import sys
import time
from contextlib import nullcontext
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

import linet
from hoja_place_core.models import DuplicateScope, ImportResult, PlaceType
from linebot.models import FlexSendMessage, TextSendMessage


REEL = "https://www.instagram.com/reel/Deoa3fXRGCb/"


def _row(name, place_id, primary_type, types, address="265宜蘭縣羅東鎮站東路190號"):
    return {
        "店家名稱": name,
        "原文店家名稱": name,
        "店家地址": address,
        "評語": "文章整理",
        "Google星等": "4.7",
        "google_rating_count": 32424,
        "預約方式": "電話: 039057988；官網: https://www.cuncyue.com/",
        "gmap_link": f"https://maps.google.com/?cid={place_id}",
        "地圖經度": "24.6735188",
        "地圖緯度": "121.7750845",
        "貼文連結": REEL,
        "primary_type": primary_type,
        "types": types,
        "google_place_id": place_id,
        "location_id": f"loc-{place_id}",
        "google_match_status": "selected",
    }


HOTEL = _row("村却國際溫泉酒店", "ChIJhotel", "hotel", ["hotel", "lodging"])
MUSEUM = _row("宜蘭國立傳統藝術中心", "ChIJmuseum", "museum", ["museum"])
BAR = _row("The Roof 190 星空酒吧", "ChIJbar", "bar", ["bar"])


@pytest.fixture
def sessions(monkeypatch):
    store = {}
    monkeypatch.setattr(linet, "MULTI_SELECT_STATE", {})
    monkeypatch.setattr(linet, "_place_save_lock", lambda sid: nullcontext())
    monkeypatch.setattr(linet, "_save_multi_select_state", lambda sid, state: store.__setitem__(sid, state))
    monkeypatch.setattr(linet, "_get_multi_select_state", lambda sid: store.get(sid))
    monkeypatch.setattr(linet, "_cleanup_multi_select_state", lambda: None)
    monkeypatch.setattr(linet, "_log_hoja_event", lambda **kwargs: None)
    monkeypatch.setattr(linet, "_notebook_display_name", lambda notebook_id: "宜蘭三天兩夜")
    return store


def _state(rows=(HOTEL, MUSEUM, BAR), saved=None):
    return {
        "kind": linet.PLACE_CAROUSEL_KIND,
        "session_id": "sid1",
        "created_at": time.time(),
        "msg": REEL,
        "user_id": "U1",
        "author": "likestrong77",
        "platform": "IG",
        "quota_line_user_id": "U1",
        "log_context": {"notebook_id": "personal:U1", "actor_line_user_id": "U1", "chat_type": "user"},
        "rows": [dict(row) for row in rows],
        "saved": dict(saved or {}),
        "notebook_name": "宜蘭三天兩夜",
    }


def _result(place_id, scope=DuplicateScope.NONE, place_type=PlaceType.HOTEL):
    return ImportResult(place_id, "personal:U1", place_type, scope, "linked", 0, ())


CTX = {"user_id": "U1", "actor_line_user_id": "U1", "chat_type": "user", "chat_group_id": ""}


# --- header badges -----------------------------------------------------------

@pytest.mark.parametrize(
    "row, label",
    [(HOTEL, "🛏️ 飯店"), (MUSEUM, "🏞️ 景點"), (BAR, "🍸 酒吧"),
     ({"primary_type": "ramen_restaurant"}, "🍜 餐廳"), ({"primary_type": "cafe"}, "🥐 咖啡廳"), ({}, "🐾 地點")],
)
def test_place_badge_uses_google_types(row, label):
    emoji, text, _color = linet._place_badge(row)
    assert f"{emoji} {text}" == label


# --- parsing into a carousel ------------------------------------------------------

def _fake_resolver(monkeypatch, rows_by_name):
    calls = []

    def _resolve(entry, *, strict_match, **_kwargs):
        calls.append((entry["name"], strict_match))
        row = rows_by_name.get(entry["name"])
        if row is None or (strict_match and row.get("google_match_status") != "selected"):
            return None
        return dict(row)

    monkeypatch.setattr(linet, "_resolve_post_place", _resolve)
    return calls


def _start(candidates, strict_match=True):
    return linet._try_start_place_carousel(
        candidates, msg=REEL, user_id="U1", author="likestrong77", text_to_check="caption",
        platform_name="IG", quota_line_user_id="U1", log_context={"notebook_id": "personal:U1"},
        strict_match=strict_match,
    )


def test_post_with_three_resolved_places_starts_a_carousel_session(monkeypatch, sessions):
    _fake_resolver(monkeypatch, {"村却": HOTEL, "傳藝": MUSEUM, "星空酒吧": BAR})

    reply = _start([{"name": "村却"}, {"name": "傳藝"}, {"name": "星空酒吧"}])

    state = sessions[reply["place_carousel_sid"]]
    assert [row["店家名稱"] for row in state["rows"]] == ["村却國際溫泉酒店", "宜蘭國立傳統藝術中心", "The Roof 190 星空酒吧"]
    assert state["kind"] == linet.PLACE_CAROUSEL_KIND
    assert state["saved"] == {}
    assert state["notebook_name"] == "宜蘭三天兩夜"


def test_single_candidate_skips_google_and_keeps_single_store_flow(monkeypatch, sessions):
    calls = _fake_resolver(monkeypatch, {"村却": HOTEL})

    assert _start([{"name": "村却"}]) is None
    assert calls == []


def test_strict_platforms_drop_unconfirmed_matches_and_need_two_places(monkeypatch, sessions):
    unsure = dict(BAR, google_match_status="llm_rejected_all")
    _fake_resolver(monkeypatch, {"村却": HOTEL, "作者品牌": unsure})

    assert _start([{"name": "村却"}, {"name": "作者品牌"}]) is None
    assert sessions == {}


def test_candidates_resolving_to_the_same_google_place_are_merged(monkeypatch, sessions):
    _fake_resolver(monkeypatch, {"村却": HOTEL, "村却酒店": HOTEL, "星空酒吧": BAR})

    reply = _start([{"name": "村却"}, {"name": "村却酒店"}, {"name": "星空酒吧"}])

    assert len(sessions[reply["place_carousel_sid"]]["rows"]) == 2


# --- carousel rendering -------------------------------------------------------------

def _footer_actions(bubble):
    return [button["action"] for button in bubble["footer"]["contents"]]


def test_carousel_has_one_card_per_place_with_save_video_map_site_and_report():
    message = linet._build_place_carousel_flex(_state())

    assert isinstance(message, FlexSendMessage)
    assert message.contents.type == "carousel"
    bubbles = message.as_json_dict()["contents"]["contents"]
    assert [bubble["header"]["contents"][0]["text"] for bubble in bubbles] == ["🛏️ 飯店", "🏞️ 景點", "🍸 酒吧"]
    hotel = bubbles[0]
    body_text = [item.get("text", "") for item in hotel["body"]["contents"]]
    assert body_text[0] == "村却國際溫泉酒店"
    assert "(32,424)" in body_text[1]
    assert "☎️ 039057988" in body_text
    actions = _footer_actions(hotel)
    assert [action["label"] for action in actions] == [
        "🦴 收藏到［宜蘭三天兩夜］", "📱 原始貼文", "➤ 開始導航", "🅿️ 停車地圖", "☎️ 電話預約", "🌐 網站預約", "Hoja AI訂位助理 (搶先體驗)", "💚 分享給好友", "🚩 回報錯誤",
    ]
    assert actions[0]["data"] == "tg_place|sid=sid1|act=save|idx=0"
    assert actions[1]["uri"] == REEL
    assert actions[2]["uri"].startswith("https://www.google.com/maps/dir/?api=1&destination=")
    assert "destination_place_id=ChIJhotel" in actions[2]["uri"]
    assert actions[3]["uri"].startswith("https://twtools.xyz/u/parking?")
    assert actions[4]["uri"] == "tel:039057988"
    assert actions[5]["uri"] == "https://www.cuncyue.com/"
    buttons = hotel["footer"]["contents"]
    assert buttons[0]["style"] == "primary" and buttons[0]["color"] == "#E28B2E"
    assert [(button["backgroundColor"], button["contents"][0]["color"]) for button in buttons[1:] if button["type"] == "box"] == [
        ("#FFF1D7", "#805A30"), ("#E6F1F8", "#366C87"),
        ("#E9F2F5", "#427B91"), ("#F1EDFA", "#8B557F"),
        ("#EEEAF7", "#7662A1"), ("#E3F5E9", "#23754B"), ("#FFF1EE", "#A65655"),
    ]
    assert actions[-1]["data"] == "tg_report|sid=sid1|idx=0"
    assert "村却國際溫泉酒店" in message.alt_text


def _body_texts(row):
    bubble = linet._build_place_bubble(row, 0, "sid1")
    return [item.get("text", "") for item in bubble["body"]["contents"]]


def test_card_keeps_post_and_google_summaries_apart():
    texts = _body_texts(dict(HOTEL, 評語="雙湯池房、早餐吃到中午", google_gemini_summary="顧客稱讚懷石料理與夜景。"))

    assert texts[texts.index("📝 貼文總結") + 1] == "雙湯池房、早餐吃到中午"
    assert texts[texts.index("💬 Google 評論總結") + 1] == "- 顧客稱讚懷石料理與夜景。"
    assert "👑 推薦餐點" not in texts


@pytest.mark.parametrize("row", [BAR, dict(HOTEL, primary_type="ramen_restaurant", types=["ramen_restaurant"])])
def test_food_places_list_recommended_dishes(row):
    texts = _body_texts(dict(row, 推薦餐點="豚骨拉麵、溏心蛋"))

    assert texts[texts.index("👑 推薦餐點") + 1] == "- 🍜 豚骨拉麵｜🍽️ 溏心蛋"


def test_booking_preview_link_in_food_card_and_help_reply(monkeypatch):
    monkeypatch.setenv("FOODIEDOG_WEB_BASE_URL", "https://example.com/platform/foodiedog")
    expected = {
        "type": "uri",
        "label": "Hoja AI訂位助理 (搶先體驗)",
        "uri": "https://example.com/platform/foodiedog/u/booking-preview",
    }
    food = linet._build_place_bubble(BAR, 0, "sid1")
    hotel = linet._build_place_bubble(HOTEL, 0, "sid1")
    help_reply = linet._handle_hoja_command(
        linet._parse_hoja_command("/?"), source_type="user", user_id="Utest"
    ).as_json_dict()

    assert expected in _footer_actions(food)
    assert expected in _footer_actions(hotel)
    assert expected in _footer_actions(help_reply["contents"]["contents"][1])


@pytest.mark.parametrize(
    "website, label",
    [("https://www.facebook.com/theroof190", "打開FB"), ("https://inline.app/booking/x", "打開inline"), ("https://www.cuncyue.com/", "🌐 網站預約")],
)
def test_website_button_keeps_fb_and_booking_platform_detection(website, label):
    bubble = linet._build_place_bubble(dict(BAR, 預約方式=f"電話: 039057988；官網: {website}"), 0, "sid1")

    assert label in [action["label"] for action in _footer_actions(bubble)]


def test_carousel_offers_save_all_as_a_quick_reply():
    message = linet._build_place_carousel_flex(_state())

    [item] = message.quick_reply.items
    assert item.action.label == "🦴 全部收藏到［宜蘭三天兩夜］"
    assert item.action.data == "tg_place|sid=sid1|act=save_all"


def test_flex_payload_stays_within_line_limits():
    message = linet._build_place_carousel_flex(_state(rows=[HOTEL] * linet.PLACE_CAROUSEL_MAX_PLACES))
    payload = message.as_json_dict()

    assert len(payload["contents"]["contents"]) <= 12
    assert len(message.alt_text) <= 400
    for bubble in payload["contents"]["contents"]:
        for action in _footer_actions(bubble):
            assert len(action["label"]) <= 20
            assert len(action.get("data", "")) <= 300


# --- saving -------------------------------------------------------------------------

class _InlineThread:
    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self.target, self.args, self.kwargs = target, args, kwargs or {}

    def start(self):
        self.target(*self.args, **self.kwargs)


class _Imports(list):
    prefetched = ()


@pytest.fixture
def saving(monkeypatch, sessions):
    # Authorization has separate real-SQL regressions; these tests isolate card saving.
    from unittest.mock import Mock
    monkeypatch.setattr(linet, "_get_db_connection", Mock)
    monkeypatch.setattr(linet, "require_access", lambda *a, **k: {"notebook_id": "personal:U1"})
    imports = _Imports()
    results = {}

    def _write(user_id, row, log_context, platform, source_url, requested_type=None, source_place_key=""):
        imports.append({"row": row, "context": log_context, "source_url": source_url, "key": source_place_key})
        return results.get(row["google_place_id"]) or _result(f"place-{row['google_place_id']}")

    monkeypatch.setattr(linet, "handle_database_operations", _write)
    monkeypatch.setattr(linet, "_reserve_daily_link_quota", lambda user: (True, False))
    monkeypatch.setattr(linet, "_build_restaurant_detail_url", lambda *args, **kwargs: "https://twtools.xyz/detail")
    monkeypatch.setattr(linet, "_build_food_journal_url", lambda *args, **kwargs: "https://twtools.xyz/map")
    prefetched = []
    monkeypatch.setattr(linet, "_prefetch_parking_cache_for_reply", lambda target, row: prefetched.append((target, row["店家名稱"])))
    monkeypatch.setattr(linet.threading, "Thread", _InlineThread)
    sessions["sid1"] = _state()
    imports.prefetched = prefetched
    return imports, results


def test_save_one_card_imports_that_place_with_its_own_source_key(saving, sessions):
    imports, _results = saving

    reply, card = linet.handle_place_carousel_postback({"sid": "sid1", "act": "save", "idx": "2"}, CTX)
    assert isinstance(card, FlexSendMessage)

    assert [item["row"]["店家名稱"] for item in imports] == ["The Roof 190 星空酒吧"]
    assert imports[0]["key"] == "ChIJbar"
    assert imports[0]["source_url"] == REEL
    assert reply.text.startswith("🦴 已收藏到［宜蘭三天兩夜］：The Roof 190 星空酒吧")
    assert "https://twtools.xyz/detail" in reply.text
    assert sessions["sid1"]["saved"] == {"2": "place-ChIJbar"}
    assert imports.prefetched == [("U1", "The Roof 190 星空酒吧")]


def test_save_all_imports_every_place_once_and_reports_duplicates(saving, sessions):
    imports, results = saving
    results["ChIJmuseum"] = _result("place-museum", scope=DuplicateScope.NOTEBOOK_PLACE)

    reply, card = linet.handle_place_carousel_postback({"sid": "sid1", "act": "save_all"}, CTX)
    assert isinstance(card, FlexSendMessage)
    [again] = linet.handle_place_carousel_postback({"sid": "sid1", "act": "save_all"}, CTX)

    assert [item["key"] for item in imports] == ["ChIJhotel", "ChIJmuseum", "ChIJbar"]
    assert reply.text.splitlines()[:3] == [
        "🦴 已收藏到［宜蘭三天兩夜］：村却國際溫泉酒店",
        "✅ 宜蘭國立傳統藝術中心 已經在［宜蘭三天兩夜］裡囉！",
        "🦴 已收藏到［宜蘭三天兩夜］：The Roof 190 星空酒吧",
    ]
    assert len(imports) == 3
    assert again.text.count("已經收藏過囉") == 3


def test_group_save_is_attributed_to_the_member_who_tapped(saving, sessions):
    imports, _results = saving
    sessions["sid1"]["user_id"] = "g_group"
    sessions["sid1"]["log_context"] = {"notebook_id": "group:C1", "chat_type": "group", "chat_group_id": "C1"}

    linet.handle_place_carousel_postback(
        {"sid": "sid1", "act": "save", "idx": "0"},
        {"user_id": "g_group", "actor_line_user_id": "U-member", "chat_type": "group", "chat_group_id": "C1"},
    )

    assert imports[0]["context"]["actor_line_user_id"] == "U-member"
    assert imports[0]["context"]["notebook_id"] == "group:C1"


def test_card_from_another_chat_or_expired_session_is_refused(saving, sessions):
    imports, _results = saving

    [other] = linet.handle_place_carousel_postback({"sid": "sid1", "act": "save", "idx": "0"}, dict(CTX, user_id="U2"))
    [expired] = linet.handle_place_carousel_postback({"sid": "gone", "act": "save", "idx": "0"}, CTX)

    assert other.text == "這組地點卡屬於別的聊天室喔。"
    assert expired.text == linet.PLACE_CAROUSEL_EXPIRED_REPLY
    assert imports == []


def test_link_quota_is_charged_once_per_carousel(saving, sessions, monkeypatch):
    charges = []
    monkeypatch.setattr(linet, "_reserve_daily_link_quota", lambda user: charges.append(user) or (True, True))

    linet.handle_place_carousel_postback({"sid": "sid1", "act": "save", "idx": "0"}, CTX)
    linet.handle_place_carousel_postback({"sid": "sid1", "act": "save", "idx": "1"}, CTX)

    assert charges == ["U1"]


def test_exhausted_quota_blocks_saving(saving, sessions, monkeypatch):
    imports, _results = saving
    monkeypatch.setattr(linet, "_reserve_daily_link_quota", lambda user: (False, False))

    [reply] = linet.handle_place_carousel_postback({"sid": "sid1", "act": "save", "idx": "0"}, CTX)

    assert reply.text == linet.DAILY_NLP_LIMIT_EXCEEDED_REPLY
    assert imports == []


def test_unclassifiable_place_asks_for_its_type_by_name(saving, sessions, monkeypatch):
    imports, _results = saving
    sessions["sid1"]["rows"][0].update(primary_type="", types=[])
    pending = {}
    monkeypatch.setattr(linet, "_save_pending_text_state", lambda sid, state: pending.__setitem__(sid, state))
    monkeypatch.setattr(linet, "_purge_expired_place_type_confirmation_states", lambda: None)

    messages = linet.handle_place_carousel_postback({"sid": "sid1", "act": "save", "idx": "0"}, CTX)

    assert imports == []
    assert "「村却國際溫泉酒店」" in messages[0].text
    [state] = pending.values()
    assert state["source_place_key"] == "ChIJhotel"


# --- reporting ----------------------------------------------------------------------

def test_first_report_tap_asks_for_a_reason(sessions):
    [reply] = linet.handle_place_report_postback({"sid": "sid1", "idx": "1"}, CTX)

    items = reply.quick_reply.items
    assert [item.action.label for item in items] == ["店家認錯了", "地址或電話錯了", "類型分錯了", "貼文沒提到這裡", "其他問題"]
    assert items[0].action.data == "tg_report|sid=sid1|idx=1|r=wrong_place"


def test_reason_tap_queues_the_report_with_place_and_post_context(sessions, monkeypatch):
    queued = []
    monkeypatch.setattr(linet, "_enqueue_codex_review", lambda *args: queued.append(args) or True)
    sessions["sid1"] = _state(saved={"1": "place-museum"})

    [reply] = linet.handle_place_report_postback({"sid": "sid1", "idx": "1", "r": "wrong_place"}, CTX)

    [(user, source_url, platform, author, payload, _score)] = queued
    assert (user, source_url, platform, author) == ("U1", REEL, "IG", "likestrong77")
    assert payload["kind"] == "user_report"
    assert payload["reason"] == "wrong_place"
    assert payload["place"]["name"] == "宜蘭國立傳統藝術中心"
    assert payload["place"]["google_place_id"] == "ChIJmuseum"
    assert payload["place"]["place_id"] == "place-museum"
    assert reply.text.startswith("收到回報")


def test_single_card_report_queues_the_saved_place_id(sessions, monkeypatch):
    queued = []
    monkeypatch.setattr(linet, "_enqueue_codex_review", lambda *args: queued.append(args) or True)

    linet.handle_place_report_postback({"pid": "place-1", "r": "wrong_info"}, CTX)

    assert queued[0][4]["place"] == {"place_id": "place-1"}


def test_failed_report_is_not_acknowledged_as_received(sessions, monkeypatch):
    monkeypatch.setattr(linet, "_enqueue_codex_review", lambda *args: False)

    [reply] = linet.handle_place_report_postback({"pid": "place-1", "r": "other"}, CTX)

    assert "送不出去" in reply.text


def test_single_place_card_carries_a_report_button():
    messages = linet.build_place_reply(_result("place-9"), dict(HOTEL))

    flex = messages[-1].as_json_dict()
    actions = [item["action"] for item in flex["contents"]["body"]["contents"] if item.get("type") == "button"]
    assert actions[-1]["data"] == "tg_report|pid=place-9"


# --- wiring ---------------------------------------------------------------------------

class _FakeBot:
    def __init__(self):
        self.pushes = []

    def push_message(self, target, message):
        self.pushes.append((target, message))


def test_url_job_pushes_the_carousel_without_importing_or_charging(monkeypatch, sessions):
    sessions["sid1"] = _state()
    monkeypatch.setattr(linet, "categorize_url", lambda *args, **kwargs: {"text": "", "place_carousel_sid": "sid1"})
    monkeypatch.setattr(linet, "_reserve_daily_link_quota", lambda *_: pytest.fail("quota is charged on first save"))
    monkeypatch.setattr(linet, "_finalize_pending_place_import", lambda *_: pytest.fail("nothing is saved before a tap"))
    bot = _FakeBot()

    linet._run_url_message_job(bot, "U1", REEL, "U1")

    [(target, message)] = bot.pushes
    assert target == "U1"
    assert message.contents.type == "carousel"


def test_postback_kv_parser_keeps_values_with_equals_signs():
    assert linet._parse_postback_kv("tg_report|sid=a|idx=1|r=x=y") == {"sid": "a", "idx": "1", "r": "x=y"}


def test_social_post_prompts_cover_travel_places_while_default_stays_restaurant_only():
    from myHuggin import HugginManager

    assert "飯店" in HugginManager._candidate_extract_prompt(8, include_places=True)
    assert "飯店" not in HugginManager._candidate_extract_prompt(8)
    manager = HugginManager.__new__(HugginManager)
    assert "景點" in manager._build_food_relevance_prompt("x", include_places=True)
    assert "景點" not in manager._build_food_relevance_prompt("x")


class _ReplyBot(_FakeBot):
    def __init__(self):
        super().__init__()
        self.replies = []

    def reply_message(self, token, message):
        self.replies.append((token, message))


class _AcceptAllHandler:
    def __init__(self, _secret):
        pass

    def handle(self, _body, _signature):
        return None


@pytest.mark.parametrize(
    "data, expected",
    [("tg_place|sid=sid1|act=save|idx=0", "🦴 已收藏到［宜蘭三天兩夜］：村却國際溫泉酒店"), ("tg_report|sid=sid1|idx=0", "哪裡不對呢")],
)
def test_webhook_routes_carousel_postbacks(saving, monkeypatch, data, expected):
    import json

    bot = _ReplyBot()
    monkeypatch.setattr(linet, "LINE_CHANNEL_ACCESS_TOKEN", "test-token")
    monkeypatch.setattr(linet, "LINE_CHANNEL_SECRET", "test-secret")
    monkeypatch.setattr(linet, "LineBotApi", lambda _token: bot)
    monkeypatch.setattr(linet, "WebhookHandler", _AcceptAllHandler)
    monkeypatch.setattr(linet, "record_inbound_event", lambda *_args: None)
    event = {
        "webhookEventId": "event-postback",
        "type": "postback",
        "replyToken": "reply-postback",
        "source": {"type": "user", "userId": "U1"},
        "postback": {"data": data},
    }

    response = linet.app.test_client().post(
        "/callback",
        data=json.dumps({"events": [event]}),
        headers={"Content-Type": "application/json", "X-Line-Signature": "sig"},
    )

    assert response.status_code == 200
    [(token, message)] = bot.replies
    assert token == "reply-postback"
    primary = message[0] if isinstance(message, list) else message
    assert primary.text.startswith(expected)


def test_long_notebook_names_are_trimmed_inside_the_brackets():
    label = linet._fit_notebook_label("🦴 收藏到", "二〇二六年十月宜蘭溫泉美食之旅超長名稱")

    assert len(label) <= linet.FLEX_BUTTON_LABEL_MAX
    assert label.startswith("🦴 收藏到［二〇二六") and label.endswith("…］")
    assert linet._fit_notebook_label("🦴 收藏到", "") == "🦴 收藏到［食記］"


def test_parking_map_link_uses_coordinates_and_the_web_base(monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    monkeypatch.setenv("FOODIEDOG_WEB_BASE_URL", "https://twtools.xyz/platform/foodiedog")
    row = dict(HOTEL, 地圖經度="24.6735188", 地圖緯度="121.7750845")
    url = linet._build_parking_map_url(row, {"notebook_id": "group:g1", "chat_type": "group", "chat_group_id": "C1"})

    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://twtools.xyz/platform/foodiedog/u/parking"
    query = parse_qs(parts.query)
    assert query["lat"] == ["24.6735188"] and query["lng"] == ["121.7750845"]
    assert query["location_id"] == ["loc-ChIJhotel"]
    assert query["notebook_id"] == ["group:g1"]
    assert query["chat_context"] == ["group"] and query["chat_group_id"] == ["C1"]


def test_card_without_coordinates_has_no_parking_button():
    row = dict(HOTEL, 地圖經度="Unknown", 地圖緯度="Unknown")
    labels = [action["label"] for action in _footer_actions(linet._build_place_bubble(row, 0, "sid1"))]

    assert "🅿️ 停車地圖" not in labels


def test_google_review_summary_is_shown_in_full():
    bubble = linet._build_place_bubble(dict(HOTEL, google_gemini_summary="很長的評論總結" * 30), 0, "sid1")
    [summary] = [item for item in bubble["body"]["contents"] if item.get("text", "").startswith("- 很長的評論總結")]

    assert "maxLines" not in summary


def test_google_review_summary_keeps_bullets_without_duplicating_them():
    texts = _body_texts(dict(HOTEL, google_gemini_summary="- 餐點很受歡迎。\n- 服務偶有延遲。"))
    assert texts[texts.index("💬 Google 評論總結") + 1] == "- 餐點很受歡迎。\n- 服務偶有延遲。"


def test_shared_hotel_preserves_demo_and_reshare_without_sender_state(monkeypatch, tmp_path):
    import place_share
    monkeypatch.setenv("FOODIEDOG_SHARE_DIR", str(tmp_path))
    monkeypatch.setenv("FOODIEDOG_SHARE_LIFF_ID", "test")
    monkeypatch.setenv("FOODIEDOG_SHARE_PICKER_ENABLED", "1")
    monkeypatch.setenv("FLASK_SECRET_KEY", "test")
    row = dict(HOTEL, 評語="飯店貼文摘要", google_gemini_summary="Google 顧客評論")
    original = linet._build_place_bubble(row, 0, "private-session", saved=True, notebook_name="private-name",
                                         log_context={"notebook_id": "private-id", "chat_type": "group",
                                                      "chat_group_id": "private-group"})
    uri = _footer_actions(original)[-2]["uri"]
    assert uri.startswith("https://liff.line.me/test?p=")
    place = place_share.resolve_token(uri.split("?p=")[1])
    shared = place_share.shared_message(place)["contents"]
    assert shared["header"] == original["header"]
    assert shared["body"] == original["body"]
    assert "private-" not in str(place) and "location_id" not in str(place)
    actions = _footer_actions(shared)
    assert [a["label"] for a in actions[1:]] == [a["label"] for a in _footer_actions(original)[1:]]
    assert all(a["type"] == "uri" for a in actions)
    assert actions[-3]["uri"].endswith("/u/booking-preview")
    assert actions[-2]["uri"] == uri
    assert actions[-1]["uri"].endswith(place["key"])
    assert actions[0]["label"] == "🦴 收藏到［我的食記］"
    assert place_share.shared_message(place)["contents"] == shared
