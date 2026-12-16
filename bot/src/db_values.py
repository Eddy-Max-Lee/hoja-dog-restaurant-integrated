from __future__ import annotations

import math


UNKNOWN_VALUES = {"", "unknown", "未知", "不知道", "none", "null"}


def optional_float(value, minimum=None, maximum=None):
    text = str(value or "").strip()
    if text.lower() in UNKNOWN_VALUES:
        return None
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    if minimum is not None and number < minimum:
        return None
    if maximum is not None and number > maximum:
        return None
    return number
