import sys
from pathlib import Path

import pytest
from linebot.models import TextSendMessage

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import linet


class _Content:
    def __init__(self, raw):
        self.content = raw


class _Bot:
    def __init__(self):
        self.pushes = []
        self.downloaded = []

    def get_message_content(self, message_id):
        self.downloaded.append(message_id)
        return _Content(b"image-bytes")

    def push_message(self, target, message):
        self.pushes.append((target, message))


@pytest.fixture
def job_env(monkeypatch):
    events = []
    quota = []
    monkeypatch.setattr(linet, "_log_hoja_event", lambda **kwargs: events.append(kwargs))
    monkeypatch.setattr(linet, "_is_daily_quota_limited_user", lambda *_: True)
    monkeypatch.setattr(linet, "_increment_daily_quota_usage", lambda *args: quota.append(args))
    return events, quota


def _run(bot):
    linet._run_image_message_job(bot, "line-user", "msg-1", "line-user", quota_line_user_id="line-user", source_type="user")


def test_image_text_flows_into_restaurant_text_handler(monkeypatch, job_env):
    events, quota = job_env
    bot = _Bot()
    seen = []
    monkeypatch.setattr(linet, "read_image_text", lambda raw: {"status": "completed", "text": "ゆふいんベアーズ\n湯布院町川上1503-3", "engine": "vision", "digest": "d"})
    monkeypatch.setattr(
        linet, "_try_handle_non_url_restaurant_text",
        lambda text, user_id, source_type, **kwargs: seen.append(text) or TextSendMessage("已找到 ゆふいんベアーズ"),
    )

    _run(bot)

    assert bot.downloaded == ["msg-1"]
    assert seen == ["ゆふいんベアーズ\n湯布院町川上1503-3"]
    assert [m.text for _t, m in bot.pushes] == ["已找到 ゆふいんベアーズ"]
    assert events[0]["event_type"] == "image_ocr_result" and events[0]["status"] == "completed"
    assert quota == [("line-user", linet.DAILY_QUOTA_USAGE_TEXT)]


def test_image_without_place_echoes_ocr_text(monkeypatch, job_env):
    bot = _Bot()
    monkeypatch.setattr(linet, "read_image_text", lambda raw: {"status": "completed", "text": "今日公休", "engine": "vision", "digest": "d"})
    monkeypatch.setattr(linet, "_try_handle_non_url_restaurant_text", lambda *args, **kwargs: None)

    _run(bot)

    assert "今日公休" in bot.pushes[0][1].text


def test_image_without_text_skips_llm_and_quota(monkeypatch, job_env):
    _events, quota = job_env
    bot = _Bot()
    monkeypatch.setattr(linet, "read_image_text", lambda raw: {"status": "empty", "text": "", "engine": "vision", "digest": "d"})
    monkeypatch.setattr(linet, "_try_handle_non_url_restaurant_text", lambda *args, **kwargs: pytest.fail("no text to parse"))

    _run(bot)

    assert bot.pushes[0][1].text == linet.IMAGE_OCR_EMPTY_REPLY
    assert quota == []


def test_image_ocr_unavailable_tells_user(monkeypatch, job_env):
    bot = _Bot()
    monkeypatch.setattr(linet, "read_image_text", lambda raw: {"status": "unavailable", "text": "", "engine": "", "digest": "d"})

    _run(bot)

    assert bot.pushes[0][1].text == linet.IMAGE_OCR_UNAVAILABLE_REPLY


def test_image_job_failure_pushes_generic_message(monkeypatch, job_env):
    bot = _Bot()

    def boom(_raw):
        raise RuntimeError("download broke")

    monkeypatch.setattr(linet, "read_image_text", boom)

    _run(bot)

    assert bot.pushes[0][1].text == linet._url_job_failure_message(RuntimeError("x"))
