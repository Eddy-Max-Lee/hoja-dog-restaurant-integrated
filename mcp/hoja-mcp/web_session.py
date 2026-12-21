"""Production authenticator: read the Hoja web login session cookie.

The web app (web/main.py) signs its Flask session with FLASK_SECRET_KEY and
stores it in the ``foodiedog_session`` cookie (Path=/ on twtools.xyz, so the
browser sends it to /oauth/consent as well). The signed-in LINE user id is
``session["line_user_id"]``. This module verifies that cookie exactly the
way Flask does (itsdangerous URLSafeTimedSerializer, salt "cookie-session",
TaggedJSONSerializer) and returns the Hoja subject for the consent step.

The deployment entrypoint must pass the SAME secret the web app uses
(FLASK_SECRET_KEY from the shared environment file). A different secret, the
default Flask cookie name ("session"), or a different session key are the
usual reasons the consent page reports "please sign in" for a signed-in
user. The secret is injected by the entrypoint; never hard-code it here.
"""
from __future__ import annotations

import hashlib
import re
from typing import Optional

from flask.json.tag import TaggedJSONSerializer
from itsdangerous import BadData, URLSafeTimedSerializer
from starlette.requests import Request

SESSION_COOKIE_NAME = "foodiedog_session"
SESSION_USER_KEY = "line_user_id"
_USER_ID = re.compile(r"^[A-Za-z0-9_:\-]{1,128}$")


def _serializer(secret_key: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(
        secret_key,
        salt="cookie-session",
        serializer=TaggedJSONSerializer(),
        signer_kwargs={"key_derivation": "hmac", "digest_method": hashlib.sha1},
    )


def subject_from_session_cookie(cookie_value: str, secret_key: str) -> Optional[str]:
    if not cookie_value or not secret_key:
        return None
    try:
        data = _serializer(secret_key).loads(cookie_value)
    except BadData:
        return None
    user_id = str((data or {}).get(SESSION_USER_KEY) or "")
    if not _USER_ID.fullmatch(user_id):
        return None
    return f"hoja:user:{user_id}"


def make_web_session_authenticator(secret_key: str):
    """Return an Authenticator for HojaAuthorization (see hoja_auth.py)."""

    async def authenticator(request: Request) -> Optional[str]:
        return subject_from_session_cookie(
            request.cookies.get(SESSION_COOKIE_NAME, ""), secret_key)

    return authenticator
