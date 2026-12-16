from __future__ import annotations

import re
from urllib.parse import urlparse


UNKNOWN_VALUES = {"", "unknown", "未知", "不知道", "none", "null"}


def _text(value) -> str:
    return str(value or "").strip()


def normalize_web_uri(value) -> str:
    raw = _text(value)
    if raw.lower() in UNKNOWN_VALUES:
        return ""
    try:
        parsed = urlparse(raw)
    except Exception:
        return ""
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return ""
    return raw


def normalize_phone_uri(value) -> str:
    raw = _text(value)
    if raw.lower() in UNKNOWN_VALUES or re.search(r"[A-Za-z]", raw):
        return ""
    compact = re.sub(r"[^0-9+]", "", raw)
    if not re.fullmatch(r"\+?\d{7,15}", compact):
        return ""
    return f"tel:{compact}"
