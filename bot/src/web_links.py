"""Absolute links into the 貪吃狗 web app, for LINE messages."""

import os

DEFAULT_WEB_BASE_URL = "https://twtools.xyz"


def web_url(path: str) -> str:
    """Return the public URL of an app path such as "/u/direct".

    FOODIEDOG_WEB_BASE_URL moves every link at once, e.g. to
    https://twtools.xyz/platform/foodiedog when the site gets its own prefix.
    It is read per call so values loaded from .env after import still apply.
    """
    base = (os.getenv("FOODIEDOG_WEB_BASE_URL") or DEFAULT_WEB_BASE_URL).strip().rstrip("/")
    return f"{base}{path}"
