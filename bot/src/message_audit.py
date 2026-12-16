from __future__ import annotations

import json
import os
from env_loader import required_secret
import re
import uuid
from typing import Any, Callable

import psycopg2


_SENSITIVE_KEYS = {
    "accesstoken",
    "apikey",
    "authorization",
    "channelsecret",
    "cookie",
    "markasreadtoken",
    "password",
    "quotetoken",
    "replytoken",
    "setcookie",
    "signature",
    "xlinesignature",
}


def _normalized_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _is_sensitive_key(key: Any) -> bool:
    normalized = _normalized_key(key)
    return (
        normalized in _SENSITIVE_KEYS
        or normalized.endswith("apikey")
        or normalized.endswith("accesstoken")
        or normalized.endswith("channelsecret")
    )


def _json_safe(value: Any, depth: int = 0) -> Any:
    if depth >= 20:
        return "<max-depth>"
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _json_safe(item, depth + 1) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item, depth + 1) for item in value]
    as_json_dict = getattr(value, "as_json_dict", None)
    if callable(as_json_dict):
        try:
            return _json_safe(as_json_dict(), depth + 1)
        except Exception:
            pass
    text = str(value)
    return text if len(text) <= 2000 else text[:2000] + "..."


def sanitize_payload(value: Any) -> Any:
    safe = _json_safe(value)
    if isinstance(safe, dict):
        return {
            str(key): sanitize_payload(item)
            for key, item in safe.items()
            if not _is_sensitive_key(key)
        }
    if isinstance(safe, list):
        return [sanitize_payload(item) for item in safe]
    return safe


def serialize_line_messages(messages: Any) -> list[Any]:
    items = list(messages) if isinstance(messages, (list, tuple)) else [messages]
    return [sanitize_payload(item) for item in items if item is not None]


def extract_content_text(payload: Any) -> str:
    found: list[str] = []

    def collect(value: Any) -> None:
        if isinstance(value, list):
            for item in value:
                collect(item)
            return
        if not isinstance(value, dict):
            return
        for key, item in value.items():
            if key in {"text", "altText", "address", "title", "label"} and isinstance(item, str):
                text = item.strip()
                if text and text not in found:
                    found.append(text)
            elif isinstance(item, (dict, list)):
                collect(item)

    collect(sanitize_payload(payload))
    return "\n".join(found)


def _message_type(payload: Any, fallback: str = "") -> str:
    items = payload if isinstance(payload, list) else [payload]
    types = [
        str(item.get("type") or "").strip()
        for item in items
        if isinstance(item, dict) and str(item.get("type") or "").strip()
    ]
    if len(items) > 1:
        return "multiple"
    return types[0] if types else str(fallback or "")


def build_audit_context(event: dict[str, Any]) -> dict[str, str]:
    payload = event if isinstance(event, dict) else {}
    source = payload.get("source") if isinstance(payload.get("source"), dict) else {}
    message = payload.get("message") if isinstance(payload.get("message"), dict) else {}
    correlation_id = str(
        payload.get("webhookEventId")
        or message.get("id")
        or uuid.uuid4().hex
    ).strip()
    source_type = str(source.get("type") or "").strip()
    source_id = str(
        source.get("groupId")
        or source.get("roomId")
        or source.get("userId")
        or ""
    ).strip()
    return {
        "correlation_id": correlation_id,
        "event_type": str(payload.get("type") or "").strip(),
        "message_type": str(message.get("type") or "").strip(),
        "actor_line_user_id": str(source.get("userId") or "").strip(),
        "source_type": source_type,
        "source_id": source_id,
    }


def _default_connection():
    return psycopg2.connect(
        dbname=os.getenv("POSTGRES_DB", "hoja"),
        user=os.getenv("POSTGRES_USER", "postgres"),
        password=required_secret("POSTGRES_PASSWORD"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=os.getenv("POSTGRES_PORT", "5432"),
    )


def _ensure_audit_table(connection) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_message_audit_logs (
                id BIGSERIAL PRIMARY KEY,
                correlation_id TEXT NOT NULL,
                direction TEXT NOT NULL,
                transport TEXT NOT NULL,
                status TEXT NOT NULL,
                event_type TEXT,
                message_type TEXT,
                actor_line_user_id TEXT,
                source_type TEXT,
                source_id TEXT,
                target_id TEXT,
                content_text TEXT,
                content_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                error_type TEXT,
                error_message TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_hoja_message_audit_correlation "
            "ON hoja_message_audit_logs(correlation_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_hoja_message_audit_actor "
            "ON hoja_message_audit_logs(actor_line_user_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_hoja_message_audit_created "
            "ON hoja_message_audit_logs(created_at)"
        )


def record_message_audit(
    context: dict[str, Any],
    direction: str,
    transport: str,
    status: str,
    payload: Any,
    *,
    target_id: str = "",
    error: Exception | None = None,
    connection_factory: Callable[[], Any] | None = None,
) -> None:
    connection = None
    try:
        sanitized = sanitize_payload(payload)
        content_json = json.dumps(sanitized, ensure_ascii=False, default=str)
        error_message = str(error or "").strip()
        if len(error_message) > 1000:
            error_message = error_message[:1000] + "..."
        factory = connection_factory or _default_connection
        connection = factory()
        _ensure_audit_table(connection)
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO hoja_message_audit_logs (
                    correlation_id, direction, transport, status,
                    event_type, message_type, actor_line_user_id,
                    source_type, source_id, target_id, content_text,
                    content_json, error_type, error_message, created_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s::jsonb, %s, %s, NOW()
                )
                """,
                (
                    str(context.get("correlation_id") or uuid.uuid4().hex),
                    str(direction or ""),
                    str(transport or ""),
                    str(status or ""),
                    str(context.get("event_type") or ""),
                    _message_type(sanitized, context.get("message_type") or "")
                    if str(direction or "") == "outbound"
                    else str(context.get("message_type") or ""),
                    str(context.get("actor_line_user_id") or ""),
                    str(context.get("source_type") or ""),
                    str(context.get("source_id") or ""),
                    str(target_id or ""),
                    extract_content_text(sanitized),
                    content_json,
                    type(error).__name__ if error is not None else "",
                    error_message,
                ),
            )
        connection.commit()
    except Exception as audit_error:
        print(f"message audit log failed: {type(audit_error).__name__}: {audit_error}")
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass


def record_inbound_event(
    context: dict[str, Any],
    event: dict[str, Any],
    *,
    connection_factory: Callable[[], Any] | None = None,
) -> None:
    record_message_audit(
        context,
        "inbound",
        "webhook",
        "received",
        event,
        connection_factory=connection_factory,
    )


class AuditedLineBotApi:
    def __init__(
        self,
        underlying: Any,
        context: dict[str, Any],
        *,
        recorder: Callable[..., None] = record_message_audit,
    ) -> None:
        self._underlying = underlying
        self.audit_context = dict(context or {})
        self._recorder = recorder

    def _record(self, transport: str, status: str, payload: Any, target_id: str, error: Exception | None = None) -> None:
        try:
            self._recorder(
                self.audit_context,
                "outbound",
                transport,
                status,
                payload,
                target_id=str(target_id or ""),
                error=error,
            )
        except Exception as audit_error:
            print(f"message audit recorder failed: {type(audit_error).__name__}: {audit_error}")

    def reply_message(self, reply_token: str, messages: Any, *args, **kwargs):
        payload = serialize_line_messages(messages)
        target_id = str(self.audit_context.get("source_id") or "")
        try:
            result = self._underlying.reply_message(reply_token, messages, *args, **kwargs)
        except Exception as error:
            self._record("reply", "failed", payload, target_id, error)
            raise
        self._record("reply", "succeeded", payload, target_id)
        return result

    def push_message(self, target_id: str, messages: Any, *args, **kwargs):
        payload = serialize_line_messages(messages)
        try:
            result = self._underlying.push_message(target_id, messages, *args, **kwargs)
        except Exception as error:
            self._record("push", "failed", payload, target_id, error)
            raise
        self._record("push", "succeeded", payload, target_id)
        return result

    def __getattr__(self, name: str):
        return getattr(self._underlying, name)
