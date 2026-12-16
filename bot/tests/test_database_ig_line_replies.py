import json
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from linebot.models import FlexSendMessage, TextSendMessage

import linet


@pytest.fixture(autouse=True)
def in_memory_preview_cache(monkeypatch):
    previews = {}
    monkeypatch.setattr(linet, "_save_multi_select_state", lambda sid, state: previews.__setitem__(sid, state))
    monkeypatch.setattr(linet, "_get_multi_select_state", lambda sid: previews.get(sid))
    monkeypatch.setattr(linet, "_cleanup_multi_select_state", lambda: None)
    monkeypatch.setattr(linet, "_notebook_display_name", lambda nb: "測試食記")


class _FakeLineBot:
    def __init__(self):
        self.pushes = []

    def push_message(self, target, message):
        self.pushes.append((target, message))


def _load_database_ig_cases():
    fixture = Path(__file__).with_name("fixtures") / "database_ig_cases.json"
    return json.loads(fixture.read_text(encoding="utf-8"))


def test_database_ig_fixtures_cover_reel_and_post_routes():
    cases = _load_database_ig_cases()

    assert {case["kind"] for case in cases} == {"reel", "post"}
    assert all(case["url"].startswith("https://www.instagram.com/") for case in cases)
    assert all(case["shop_name"].strip() for case in cases)


@pytest.mark.parametrize(
    "case",
    _load_database_ig_cases(),
    ids=lambda case: case["case_id"],
)
def test_database_ig_urls_route_through_ig_handler(monkeypatch, case):
    calls = []

    def fake_handle(msg, user_id, crawler_fn, platform_name, **kwargs):
        calls.append((msg, user_id, crawler_fn, platform_name))
        return {"text": "已路由"}

    monkeypatch.setattr(linet, "_handle_social_post", fake_handle)

    result = linet.categorize_url(case["url"], "line-user", source_type="user")

    assert result == {"text": "已路由"}
    assert calls == [
        (case["url"], "line-user", linet.PostManager.getIgPost, "IG")
    ]


def _restaurant_reply(case, source_url):
    return {
        "text": "legacy text",
        "restaurant_data": {
            "店家名稱": case["shop_name"],
            "Google店家名稱": case["shop_name"],
            "店家地址": case["address"],
            "評語": case["summary"],
            "推薦餐點": case["dishes"],
            "Google星等": "4.6",
            "google_rating_count": 268,
            "google_gemini_summary": "顧客肯定餐點風味與店家特色。",
            "google_gemini_summary_source": "review",
            "google_gemini_disclosure": "摘要由 Gemini 生成",
            "貼文連結": source_url,
            "ai_labels": ["😋 好吃"],
        },
        "gmap_link": "https://maps.example.com/store",
        "shop_name": case["shop_name"],
        "reservation_info": "不知道",
        "quota_success": True,
    }


@pytest.mark.parametrize(
    "case",
    _load_database_ig_cases(),
    ids=lambda case: case["case_id"],
)
def test_database_ig_case_builds_non_empty_line_payload(monkeypatch, case):
    bot = _FakeLineBot()
    monkeypatch.setattr(
        linet,
        "categorize_url",
        lambda msg, *_args, **_kwargs: _restaurant_reply(case, msg),
    )
    monkeypatch.setattr(linet, "_get_current_notebook_id", lambda **kwargs: "personal:test")
    monkeypatch.setattr(
        linet,
        "_build_restaurant_detail_url",
        lambda *args, **kwargs: "https://twtools.xyz/u/detail",
    )
    monkeypatch.setattr(linet, "_is_daily_quota_limited_user", lambda *_: False)
    monkeypatch.setattr(linet, "_build_super_bad_reply", lambda *_: None)
    monkeypatch.setattr(
        linet,
        "_prefetch_parking_cache_for_reply",
        lambda *args, **kwargs: None,
    )

    linet._run_url_message_job(
        bot,
        "line-user",
        case["url"],
        "line-user",
        source_type="user",
    )

    assert len(bot.pushes) == 2
    target, text_message = bot.pushes[0]
    assert target == "line-user"
    assert isinstance(text_message, TextSendMessage)
    assert isinstance(bot.pushes[1][1], FlexSendMessage)
    assert case["shop_name"] in text_message.text
    assert case["summary"] in text_message.text
    assert "🤖 AI 總結" in text_message.text
    assert text_message.as_json_dict()["text"].strip()
    assert bot.pushes[1][1].as_json_dict()["contents"]["footer"]["contents"]


def test_partial_restaurant_without_actions_sends_text_only(monkeypatch):
    monkeypatch.setattr(
        linet.HugginManager,
        "generate_restaurant_labels",
        lambda *args, **kwargs: [],
    )
    reply = {
        "restaurant_data": {
            "店家名稱": "只有基本資料的店",
            "店家地址": "台北市測試路1號",
            "評語": "目前只有基本店家資料。",
            "推薦餐點": "不知道",
            "Google星等": "不知道",
        },
        "gmap_link": "",
        "reservation_info": "不知道",
    }

    messages = linet._build_restaurant_success_message(reply, line_user_id="line-user")

    assert len(messages) == 1
    assert isinstance(messages[0], TextSendMessage)
    assert "只有基本資料的店" in messages[0].text
    assert "Google 星等未提供" in messages[0].text
    assert "🤖 AI 總結" not in messages[0].text


def test_label_provider_failure_still_builds_restaurant_messages(monkeypatch):
    def fail_labels(*args, **kwargs):
        raise TimeoutError("label provider timed out")

    monkeypatch.setattr(linet.HugginManager, "generate_restaurant_labels", fail_labels)
    case = _load_database_ig_cases()[0]
    reply = _restaurant_reply(case, case["url"])
    reply["restaurant_data"].pop("ai_labels")

    messages = linet._build_restaurant_success_message(reply, line_user_id="line-user")

    assert len(messages) == 2
    assert "這家店，無法被貪吃狗定義" in messages[0].text


def test_database_ig_crawl_failure_pushes_recovery_message(monkeypatch):
    bot = _FakeLineBot()
    case = _load_database_ig_cases()[0]
    monkeypatch.setattr(
        linet.PostManager,
        "getIgPost",
        lambda _url: ("unknown_user", "Unknown", {}),
    )
    monkeypatch.setattr(linet, "_log_hoja_event", lambda **kwargs: None)
    monkeypatch.setattr(linet, "_build_super_bad_reply", lambda *_: None)

    linet._run_url_message_job(
        bot,
        "line-user",
        case["url"],
        "line-user",
        source_type="user",
    )

    assert len(bot.pushes) == 1
    message = bot.pushes[0][1]
    assert isinstance(message, TextSendMessage)
    assert "抓不到這篇 IG 貼文內容" in message.text
    assert "直接貼上貼文內文" in message.text


def test_unreadable_ig_profile_gets_profile_recovery_message(monkeypatch):
    bot = _FakeLineBot()
    logged = []
    monkeypatch.setattr(linet.PostManager, "getIgPost", lambda _url: ("restaurant_account", "Unknown", {}))
    monkeypatch.setattr(linet, "_log_hoja_event", lambda **kwargs: logged.append(kwargs))

    linet._run_url_message_job(
        bot,
        "line-user",
        "https://www.instagram.com/restaurant_account/",
        "line-user",
        source_type="user",
    )

    assert len(bot.pushes) == 1
    assert "讀不到這個 IG 個人檔案的自介" in bot.pushes[0][1].text
    assert "跟美食無關" not in bot.pushes[0][1].text
    assert any(entry.get("detail", {}).get("reason_code") == "profile_text_unavailable" for entry in logged)
