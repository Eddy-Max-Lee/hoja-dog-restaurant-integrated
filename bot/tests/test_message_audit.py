import json
import sys
from pathlib import Path

import pytest
from linebot.models import FlexSendMessage, TextSendMessage


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from message_audit import (
    AuditedLineBotApi,
    build_audit_context,
    extract_content_text,
    record_inbound_event,
    record_message_audit,
    sanitize_payload,
    serialize_line_messages,
)


class _FakeCursor:
    def __init__(self, statements):
        self.statements = statements

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, statement, params=None):
        self.statements.append((str(statement), params))


class _FakeConnection:
    def __init__(self):
        self.statements = []
        self.commits = 0
        self.closed = False

    def cursor(self):
        return _FakeCursor(self.statements)

    def commit(self):
        self.commits += 1

    def close(self):
        self.closed = True


class _FakeLineApi:
    def __init__(self, error=None):
        self.error = error
        self.replies = []
        self.pushes = []
        self.profile_calls = []

    def reply_message(self, reply_token, messages):
        self.replies.append((reply_token, messages))
        if self.error:
            raise self.error
        return "reply-ok"

    def push_message(self, target_id, messages):
        self.pushes.append((target_id, messages))
        if self.error:
            raise self.error
        return "push-ok"

    def get_profile(self, user_id):
        self.profile_calls.append(user_id)
        return {"displayName": "Tester"}


def _context():
    return {
        "correlation_id": "webhook-123",
        "event_type": "message",
        "message_type": "text",
        "actor_line_user_id": "U123",
        "source_type": "user",
        "source_id": "U123",
    }


def _insert_params(connection):
    inserts = [params for statement, params in connection.statements if "INSERT INTO hoja_message_audit_logs" in statement]
    assert len(inserts) == 1
    return inserts[0]


def test_sanitize_payload_recursively_removes_credentials():
    payload = {
        "replyToken": "secret-reply",
        "message": {
            "text": "完整訊息",
            "quoteToken": "secret-quote",
            "nested": [{"markAsReadToken": "secret-read", "safe": "kept"}],
        },
        "Authorization": "Bearer secret",
        "X-Line-Signature": "secret-signature",
        "api_key": "secret-api-key",
        "lineChannelSecret": "secret-channel",
        "userId": "U123",
    }

    sanitized = sanitize_payload(payload)

    assert sanitized == {
        "message": {"text": "完整訊息", "nested": [{"safe": "kept"}]},
        "userId": "U123",
    }
    assert "secret" not in str(sanitized)


def test_serialize_line_messages_preserves_text_flex_and_multiple_payloads():
    messages = [
        TextSendMessage(text="第一則完整回覆"),
        FlexSendMessage(
            alt_text="餐廳卡片",
            contents={
                "type": "bubble",
                "body": {
                    "type": "box",
                    "layout": "vertical",
                    "contents": [{"type": "text", "text": "就饗鐵板燒"}],
                },
            },
        ),
    ]

    payload = serialize_line_messages(messages)

    assert payload[0] == {"type": "text", "text": "第一則完整回覆"}
    assert payload[1]["type"] == "flex"
    assert payload[1]["altText"] == "餐廳卡片"
    assert payload[1]["contents"]["body"]["contents"][0]["text"] == "就饗鐵板燒"
    assert extract_content_text(payload) == "第一則完整回覆\n餐廳卡片\n就饗鐵板燒"


def test_build_audit_context_uses_webhook_event_id_and_source_metadata():
    event = {
        "webhookEventId": "event-456",
        "type": "message",
        "source": {"type": "group", "groupId": "C456", "userId": "U456"},
        "message": {"id": "message-456", "type": "location", "address": "台北市測試路1號"},
    }

    context = build_audit_context(event)

    assert context == {
        "correlation_id": "event-456",
        "event_type": "message",
        "message_type": "location",
        "actor_line_user_id": "U456",
        "source_type": "group",
        "source_id": "C456",
    }


def test_record_inbound_event_writes_sanitized_complete_event():
    event = {
        "webhookEventId": "webhook-123",
        "type": "message",
        "replyToken": "must-not-be-stored",
        "source": {"type": "user", "userId": "U123"},
        "message": {"id": "M123", "type": "text", "text": "收到的全文"},
    }
    connection = _FakeConnection()

    record_inbound_event(_context(), event, connection_factory=lambda: connection)

    params = _insert_params(connection)
    assert params[1:4] == ("inbound", "webhook", "received")
    assert params[5] == "text"
    assert params[10] == "收到的全文"
    stored_payload = json.loads(params[11])
    assert stored_payload["message"]["text"] == "收到的全文"
    assert "replyToken" not in stored_payload
    assert connection.commits == 1
    assert connection.closed is True


def test_record_message_audit_swallows_database_failure(capsys):
    def broken_connection():
        raise RuntimeError("database unavailable")

    record_message_audit(
        _context(),
        "outbound",
        "push",
        "succeeded",
        {"type": "text", "text": "仍應送出"},
        connection_factory=broken_connection,
    )

    assert "message audit log failed" in capsys.readouterr().out


def test_record_message_audit_uses_outbound_payload_message_type():
    connection = _FakeConnection()

    record_message_audit(
        _context(),
        "outbound",
        "push",
        "succeeded",
        [{"type": "flex", "altText": "餐廳卡片", "contents": {"type": "bubble"}}],
        target_id="U123",
        connection_factory=lambda: connection,
    )

    params = _insert_params(connection)
    assert params[5] == "flex"


def test_audited_line_api_records_success_without_storing_reply_token():
    underlying = _FakeLineApi()
    records = []
    adapter = AuditedLineBotApi(underlying, _context(), recorder=lambda *args, **kwargs: records.append((args, kwargs)))
    message = TextSendMessage(text="完整回覆")

    result = adapter.reply_message("secret-reply-token", message)

    assert result == "reply-ok"
    assert underlying.replies == [("secret-reply-token", message)]
    assert len(records) == 1
    args, kwargs = records[0]
    assert args[1:4] == ("outbound", "reply", "succeeded")
    assert args[4] == [{"type": "text", "text": "完整回覆"}]
    assert kwargs["target_id"] == "U123"
    assert "secret-reply-token" not in str(records)


def test_audited_line_api_records_failure_and_reraises_original_error():
    error = RuntimeError("LINE rejected payload")
    underlying = _FakeLineApi(error=error)
    records = []
    adapter = AuditedLineBotApi(underlying, _context(), recorder=lambda *args, **kwargs: records.append((args, kwargs)))

    with pytest.raises(RuntimeError) as raised:
        adapter.push_message("C999", TextSendMessage(text="失敗內容"))

    assert raised.value is error
    assert len(records) == 1
    args, kwargs = records[0]
    assert args[1:4] == ("outbound", "push", "failed")
    assert kwargs["target_id"] == "C999"
    assert kwargs["error"] is error


def test_audited_line_api_still_sends_when_audit_recorder_fails():
    underlying = _FakeLineApi()

    def broken_recorder(*_args, **_kwargs):
        raise RuntimeError("audit unavailable")

    adapter = AuditedLineBotApi(underlying, _context(), recorder=broken_recorder)
    message = TextSendMessage(text="不能被稽核錯誤阻擋")

    assert adapter.push_message("U123", message) == "push-ok"
    assert underlying.pushes == [("U123", message)]


def test_audited_line_api_delegates_other_methods():
    underlying = _FakeLineApi()
    adapter = AuditedLineBotApi(underlying, _context(), recorder=lambda *_args, **_kwargs: None)

    assert adapter.get_profile("U123") == {"displayName": "Tester"}
    assert underlying.profile_calls == ["U123"]
