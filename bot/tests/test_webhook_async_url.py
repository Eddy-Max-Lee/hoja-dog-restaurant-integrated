import sys
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from linebot.models import FlexSendMessage, TextSendMessage

import linet


@pytest.fixture(autouse=True)
def notebook_label_without_database(monkeypatch):
    previews = {}
    monkeypatch.setattr(linet, "_save_multi_select_state", lambda sid, state: previews.__setitem__(sid, state))
    monkeypatch.setattr(linet, "_get_multi_select_state", lambda sid: previews.get(sid))
    monkeypatch.setattr(linet, "_cleanup_multi_select_state", lambda: None)
    monkeypatch.setattr(linet, "_notebook_display_name", lambda *_: "測試食記")


class _FakeThread:
    created = []

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self.target = target
        self.args = args
        self.kwargs = kwargs or {}
        self.daemon = daemon
        self.started = False
        self.__class__.created.append(self)

    def start(self):
        self.started = True


class _FakeLineBot:
    def __init__(self):
        self.pushes = []

    def push_message(self, target, message):
        self.pushes.append((target, message))


class _RejectSecondPushBot(_FakeLineBot):
    def push_message(self, target, message):
        self.pushes.append((target, message))
        if len(self.pushes) == 2:
            raise RuntimeError("LINE rejected optional flex")


class _FakeWebhookHandler:
    def __init__(self, _secret):
        pass

    def handle(self, _body, _signature):
        return None


def _restaurant_reply():
    data = {
        "店家名稱": "慧茗美食坊",
        "Google店家名稱": "慧茗精緻美食",
        "店家地址": "高雄市苓雅區三多二路61號",
        "評語": "排骨酥脆，滷肉飯香氣足。",
        "推薦餐點": "排骨飯、滷肉飯",
        "Google星等": "4.4",
        "google_gemini_summary": "顧客喜歡酥脆排骨與古早味餐點。",
        "ai_labels": ["😋 好吃"],
    }
    return {
        "text": "legacy text",
        "restaurant_data": data,
        "gmap_link": "https://maps.example.com/store",
        "shop_name": "慧茗美食坊",
        "reservation_info": "電話: 077115161",
        "location_id": "loc-1",
        "quota_success": True,
    }


def test_dispatch_url_message_starts_daemon_job_without_running_it_inline(monkeypatch):
    _FakeThread.created = []
    monkeypatch.setattr(linet.threading, "Thread", _FakeThread)
    bot = _FakeLineBot()

    linet._dispatch_url_message_async(
        bot,
        "line-user",
        "https://www.instagram.com/reel/example/",
        "line-user",
        quota_line_user_id="line-user",
        source_type="user",
    )

    assert len(_FakeThread.created) == 1
    job = _FakeThread.created[0]
    assert job.target is linet._run_url_message_job
    assert job.daemon is True
    assert job.started is True
    assert bot.pushes == []


def test_line_callback_dispatches_url_without_running_crawler_inline(monkeypatch, capsys):
    dispatched = []
    audited = []
    monkeypatch.setattr(linet, "LINE_CHANNEL_ACCESS_TOKEN", "test-token")
    monkeypatch.setattr(linet, "LINE_CHANNEL_SECRET", "test-secret")
    monkeypatch.setattr(linet, "LineBotApi", lambda _token: _FakeLineBot())
    monkeypatch.setattr(linet, "WebhookHandler", _FakeWebhookHandler)
    monkeypatch.setattr(
        linet,
        "record_inbound_event",
        lambda context, event: audited.append((context, event)),
    )
    monkeypatch.setattr(linet, "_should_block_for_daily_quota", lambda *_: False)
    monkeypatch.setattr(
        linet,
        "_dispatch_url_message_async",
        lambda *args, **kwargs: dispatched.append((args, kwargs)),
    )
    monkeypatch.setattr(
        linet,
        "categorize_url",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("crawler ran inside webhook")),
    )
    payload = {
        "events": [
            {
                "webhookEventId": "webhook-url-1",
                "type": "message",
                "replyToken": "reply-token",
                "source": {"type": "user", "userId": "line-user"},
                "message": {
                    "id": "message-url-1",
                    "type": "text",
                    "text": "https://www.instagram.com/reel/example/",
                },
            }
        ]
    }

    response = linet.app.test_client().post(
        "/callback",
        data=json.dumps(payload),
        headers={"Content-Type": "application/json", "X-Line-Signature": "test-signature"},
    )

    assert response.status_code == 200
    assert response.get_data(as_text=True) == "OK"
    assert len(dispatched) == 1
    assert isinstance(dispatched[0][0][0], linet.AuditedLineBotApi)
    assert dispatched[0][0][0].audit_context["correlation_id"] == "webhook-url-1"
    assert dispatched[0][0][1:4] == (
        "line-user",
        "https://www.instagram.com/reel/example/",
        "line-user",
    )
    assert len(audited) == 1
    assert audited[0][0]["correlation_id"] == "webhook-url-1"
    assert audited[0][1]["message"]["text"].startswith("https://www.instagram.com")
    assert "reply-token" not in capsys.readouterr().out


def test_line_callback_audits_every_inbound_event(monkeypatch):
    audited = []
    monkeypatch.setattr(linet, "LINE_CHANNEL_ACCESS_TOKEN", "test-token")
    monkeypatch.setattr(linet, "LINE_CHANNEL_SECRET", "test-secret")
    monkeypatch.setattr(linet, "LineBotApi", lambda _token: _FakeLineBot())
    monkeypatch.setattr(linet, "WebhookHandler", _FakeWebhookHandler)
    monkeypatch.setattr(
        linet,
        "record_inbound_event",
        lambda context, event: audited.append((context, event)),
    )
    monkeypatch.setattr(linet, "_parse_hoja_command", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(linet, "_looks_like_hoja_command_candidate", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(linet, "_parse_semantic_hoja_command", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(linet, "_try_handle_non_url_restaurant_text", lambda *_args, **_kwargs: None)
    payload = {
        "events": [
            {
                "webhookEventId": "event-one",
                "type": "message",
                "replyToken": "reply-one",
                "source": {"type": "user", "userId": "line-user"},
                "message": {"id": "message-one", "type": "text", "text": "hello"},
            },
            {
                "webhookEventId": "event-two",
                "type": "follow",
                "replyToken": "reply-two",
                "source": {"type": "user", "userId": "line-user"},
            },
        ]
    }

    response = linet.app.test_client().post(
        "/callback",
        data=json.dumps(payload),
        headers={"Content-Type": "application/json", "X-Line-Signature": "test-signature"},
    )

    assert response.status_code == 200
    assert [row[0]["correlation_id"] for row in audited] == ["event-one", "event-two"]
    assert [row[0]["event_type"] for row in audited] == ["message", "follow"]


class _RecordingReplyBot(_FakeLineBot):
    def __init__(self):
        super().__init__()
        self.replies = []

    def reply_message(self, token, message):
        self.replies.append((token, message))


def test_line_callback_replies_once_to_private_image_message(monkeypatch):
    bot = _RecordingReplyBot()
    monkeypatch.setattr(linet, "LINE_CHANNEL_ACCESS_TOKEN", "test-token")
    monkeypatch.setattr(linet, "LINE_CHANNEL_SECRET", "test-secret")
    monkeypatch.setattr(linet, "LineBotApi", lambda _token: bot)
    monkeypatch.setattr(linet, "WebhookHandler", _FakeWebhookHandler)
    monkeypatch.setattr(linet, "record_inbound_event", lambda *_args: None)
    monkeypatch.setattr(linet, "_should_block_for_daily_quota", lambda *_args: False)
    dispatched = []
    monkeypatch.setattr(
        linet,
        "_dispatch_image_message_async",
        lambda _bot, target, message_id, user_id, **kwargs: dispatched.append((target, message_id, user_id)),
    )
    payload = {
        "events": [
            {
                "webhookEventId": "event-image",
                "type": "message",
                "replyToken": "reply-image",
                "source": {"type": "user", "userId": "line-user"},
                "message": {"id": "message-image", "type": "image"},
            }
        ]
    }

    response = linet.app.test_client().post(
        "/callback",
        data=json.dumps(payload),
        headers={"Content-Type": "application/json", "X-Line-Signature": "test-signature"},
    )

    assert response.status_code == 200
    # A second reply on the same token is rejected by LINE ("Invalid reply token").
    assert [token for token, _message in bot.replies] == ["reply-image"]
    assert "跌了一跤" not in bot.replies[0][1].text
    assert bot.replies[0][1].text == linet.IMAGE_OCR_ACK_REPLY
    # OCR runs off the webhook thread and answers with push messages.
    assert dispatched == [("line-user", "message-image", "line-user")]


def test_line_callback_ignores_group_images(monkeypatch):
    bot = _RecordingReplyBot()
    monkeypatch.setattr(linet, "LINE_CHANNEL_ACCESS_TOKEN", "test-token")
    monkeypatch.setattr(linet, "LINE_CHANNEL_SECRET", "test-secret")
    monkeypatch.setattr(linet, "LineBotApi", lambda _token: bot)
    monkeypatch.setattr(linet, "WebhookHandler", _FakeWebhookHandler)
    monkeypatch.setattr(linet, "record_inbound_event", lambda *_args: None)
    monkeypatch.setattr(linet, "_get_group_name", lambda *_args: "")
    dispatched = []
    monkeypatch.setattr(linet, "_dispatch_image_message_async", lambda *args, **kwargs: dispatched.append(args))
    payload = {
        "events": [
            {
                "webhookEventId": "event-group-image",
                "type": "message",
                "replyToken": "reply-group-image",
                "source": {"type": "group", "groupId": "group-1", "userId": "line-user"},
                "message": {"id": "message-image", "type": "image"},
            }
        ]
    }

    response = linet.app.test_client().post(
        "/callback",
        data=json.dumps(payload),
        headers={"Content-Type": "application/json", "X-Line-Signature": "test-signature"},
    )

    assert response.status_code == 200
    assert bot.replies == []
    assert dispatched == []


def test_background_url_job_pushes_copyable_text_then_flex(monkeypatch):
    bot = _FakeLineBot()
    monkeypatch.setattr(linet, "categorize_url", lambda *args, **kwargs: _restaurant_reply())
    monkeypatch.setattr(linet, "_get_current_notebook_id", lambda **kwargs: "personal:line-user")
    monkeypatch.setattr(linet, "_build_restaurant_detail_url", lambda *args, **kwargs: "https://twtools.xyz/u/detail")
    monkeypatch.setattr(linet, "_is_daily_quota_limited_user", lambda *_: False)
    monkeypatch.setattr(linet, "_build_super_bad_reply", lambda *_: None)
    monkeypatch.setattr(linet, "_prefetch_parking_cache_for_reply", lambda *args, **kwargs: None)

    linet._run_url_message_job(
        bot,
        "line-user",
        "https://www.instagram.com/reel/example/",
        "line-user",
        quota_line_user_id="line-user",
        source_type="user",
    )

    assert len(bot.pushes) == 2
    assert bot.pushes[0][0] == "line-user"
    assert isinstance(bot.pushes[0][1], TextSendMessage)
    assert isinstance(bot.pushes[1][1], FlexSendMessage)


def test_background_url_job_renders_a_generic_place_data_payload(monkeypatch):
    bot = _FakeLineBot()
    legacy_reply = _restaurant_reply()
    reply = {
        "place_data": legacy_reply["restaurant_data"],
        "gmap_link": legacy_reply["gmap_link"],
        "reservation_info": legacy_reply["reservation_info"],
        "quota_success": True,
    }
    monkeypatch.setattr(linet, "categorize_url", lambda *args, **kwargs: reply)
    monkeypatch.setattr(linet, "_is_daily_quota_limited_user", lambda *_: False)
    monkeypatch.setattr(linet, "_get_current_notebook_id", lambda **kwargs: "personal:line-user")
    monkeypatch.setattr(linet, "_build_restaurant_detail_url", lambda *args, **kwargs: "")
    monkeypatch.setattr(linet, "_build_food_journal_url", lambda *args, **kwargs: "")
    monkeypatch.setattr(linet, "_build_super_bad_reply", lambda *_: None)

    linet._run_url_message_job(
        bot, "line-user", "https://www.instagram.com/reel/example/", "line-user"
    )

    assert "慧茗美食坊" in bot.pushes[0][1].text
    assert isinstance(bot.pushes[1][1], FlexSendMessage)


def test_optional_flex_failure_does_not_send_whole_job_failure(monkeypatch):
    bot = _RejectSecondPushBot()
    monkeypatch.setattr(linet, "categorize_url", lambda *args, **kwargs: _restaurant_reply())
    monkeypatch.setattr(linet, "_get_current_notebook_id", lambda **kwargs: "personal:line-user")
    monkeypatch.setattr(linet, "_build_restaurant_detail_url", lambda *args, **kwargs: "https://twtools.xyz/u/detail")
    monkeypatch.setattr(linet, "_is_daily_quota_limited_user", lambda *_: False)
    monkeypatch.setattr(linet, "_build_super_bad_reply", lambda *_: None)
    monkeypatch.setattr(linet, "_prefetch_parking_cache_for_reply", lambda *args, **kwargs: None)

    linet._run_url_message_job(
        bot,
        "line-user",
        "https://www.instagram.com/reel/example/",
        "line-user",
        source_type="user",
    )

    assert len(bot.pushes) == 2
    assert isinstance(bot.pushes[0][1], TextSendMessage)
    assert isinstance(bot.pushes[1][1], FlexSendMessage)


def test_background_url_job_pushes_failure_instead_of_silently_dying(monkeypatch):
    bot = _FakeLineBot()
    monkeypatch.setattr(
        linet,
        "categorize_url",
        lambda *args, **kwargs: (_ for _ in ()).throw(TimeoutError("AI request exceeded 7 seconds")),
    )

    linet._run_url_message_job(
        bot,
        "line-user",
        "https://www.instagram.com/reel/example/",
        "line-user",
        source_type="user",
    )

    assert len(bot.pushes) == 1
    message = bot.pushes[0][1]
    assert isinstance(message, TextSendMessage)
    assert "處理逾時" in message.text


@pytest.mark.parametrize("result", [None, "", {}])
def test_private_background_url_job_pushes_no_data_fallback(monkeypatch, result):
    bot = _FakeLineBot()
    monkeypatch.setattr(linet, "categorize_url", lambda *args, **kwargs: result)

    linet._run_url_message_job(
        bot,
        "line-user",
        "https://www.instagram.com/reel/example/",
        "line-user",
        source_type="user",
    )

    assert len(bot.pushes) == 1
    message = bot.pushes[0][1]
    assert isinstance(message, TextSendMessage)
    assert message.text == (
        "這次沒有取得可用的餐廳資料。"
        "請確認連結可公開瀏覽，或直接貼上貼文內文、店名與地址。"
    )


def test_group_background_url_job_keeps_explicit_silence(monkeypatch):
    bot = _FakeLineBot()
    monkeypatch.setattr(
        linet,
        "categorize_url",
        lambda *args, **kwargs: {"silent_group": True, "text": "不應傳送"},
    )

    linet._run_url_message_job(
        bot,
        "group-id",
        "https://www.instagram.com/reel/example/",
        "line-user",
        source_type="group",
    )

    assert bot.pushes == []
