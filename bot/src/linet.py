# deploy test

#Web Interface                 http://127.0.0.1:4040
#Forwarding                    https://9bde-2400-8902-00-f03c-92ff-feff-1730.ngrok.io -> http://localhost:5000

from flask import Flask, request, jsonify
import re
import psycopg2
import requests
from psycopg2 import sql
import sys, os
import traceback
import time
import uuid
import hashlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
import hmac
from datetime import datetime, timedelta
from urllib.parse import parse_qs, quote, urlencode, urlparse
sys.path.append(os.path.dirname(__file__))

from quota_policy import is_new_user_unlimited, is_platinum_member
from reply_delivery import ReplyDelivery, claim_event, enabled_for as url_reply_enabled
from google_maps_domains import GOOGLE_DOMAINS

from notebook_access import (resolve_notebook as authorized_notebook, list_notebooks as authorized_notebooks,
                             require_access, observe_group_member, sync_group_notebook, grant_member)

from action_uri import normalize_phone_uri, normalize_web_uri

# import mypsdb
# from mypsdb import *
from mypsdb import (
    DatabaseManager,
    create_place_import_service,
    ensure_notebook_registry_table,
    payload_location_id,
)
from hoja_place_core.legacy import candidate_from_recorder_payload
from hoja_place_core.classification import classify_provider_types
from hoja_place_core.models import ImportRequest, PlaceType
from myPostCrawl import PostManager
#from myOpenAi import OpenaiManager
from myHuggin import HugginManager
from myGeo import GeoManager
from parking_cache import fetch_nearby_parking_lots
from web_links import web_url
from place_share import (share_action, load_card, flex_button as _place_flex_button,
                         booking_preview_button as _booking_preview_button)
from tanchigou_draw import parse_tanchigou_draw_command, handle_group_draw_command
from env_loader import load_env, required_secret
from message_audit import AuditedLineBotApi, build_audit_context, record_inbound_event, sanitize_payload
from image_ocr import read_image_text

# ?? json ?????,?????????
import json

# ?? LINE Message API ?????
from linebot import LineBotApi, WebhookHandler
from linebot.exceptions import InvalidSignatureError
from linebot.models import MessageEvent, TextMessage, TextSendMessage


import zlib # Hash
import threading

from linebot.models import (
    FlexSendMessage,
    MessageAction,
    PostbackAction,
    QuickReply,
    QuickReplyButton,
)

load_env()

LINE_CHANNEL_ACCESS_TOKEN = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
LINE_CHANNEL_SECRET = os.getenv("LINE_CHANNEL_SECRET")

HOJA_PREFIX_INTERNAL = "__HOJA__"
FLEX_COLOR_BG = "#FFF7EC"
FLEX_COLOR_PANEL = "#FFF9F0"
FLEX_COLOR_LINE = "#C8B79F"
FLEX_COLOR_TEXT = "#3D3124"
FLEX_COLOR_SUBTEXT = "#6A5A45"
FLEX_COLOR_PRIMARY = "#557A54"
FLEX_COLOR_PRIMARY_LIGHT = "#8BB089"
FLEX_COLOR_ACCENT = "#8B5E3C"
FLEX_COLOR_ACCENT_LIGHT = "#ECD0B0"
FLEX_COLOR_MAP_BUTTON = "#557A54"
FLEX_COLOR_JOURNAL_BUTTON = "#2F6E7A"
FLEX_COLOR_PHONE_BUTTON = "#A86A2C"
FLEX_COLOR_WEBSITE_BUTTON = "#7A4E7E"
FLEX_COLOR_REPORT_BUTTON = "#B5534A"
FLEX_COLOR_PARKING_BUTTON = "#3F5E8C"
HOJA_ACTION_SHOW_HELP = "show_help_flex"
HOJA_ACTION_ACTIVATE = "activate_hoja"
HOJA_ACTION_MUTE = "mute_hoja"
HOJA_ACTION_NEW_NOTEBOOK = "create_new_food_journal"
HOJA_ACTION_SHOW_CURRENT = "show_current_food_journal"
HOJA_ACTION_CHANGE_CURRENT = "change_current_food_journal"
HOJA_ACTION_OPEN_CURRENT = "open_current_food_journal"
HOJA_ACTION_CREATE_VOTE = "create_vote_flex_from_current_journal"
DAILY_NLP_LIMIT_EXCEEDED_REPLY = '你本日的"自然語言處理token"已用完，請盡量用指令操作Hoja'
DAILY_QUOTA_USAGE_TEXT = "plain_text"
DAILY_QUOTA_USAGE_LINK = "link_success"
DAILY_QUOTA_DEFAULT_LIMIT = 10
DAILY_QUOTA_DEFAULT_MAX_LEVEL = 5
# Type choices are intentionally short-lived: a LINE postback can be replayed,
# so the database claim is valid for only fifteen minutes.
PLACE_TYPE_CONFIRMATION_TTL_SECONDS = 15 * 60
PLACE_TYPE_CONFIRMATION_PURGE_BATCH_SIZE = 100
DUPLICATE_WARNING = "這家已經存過了，小心不要把朋友傳給你的貼文又回傳給他"

HOJA_COMMAND_SPECS = [
    {
        "action": HOJA_ACTION_SHOW_HELP,
        "canonical": "貪吃狗！怎麼用？",
        "suffixes": ["怎麼用？", "陪我玩", "?"],
    },
    {
        "action": HOJA_ACTION_ACTIVATE,
        "canonical": "貪吃狗啟動",
        "suffixes": ["啟動", "起床", "s"],
    },
    {
        "action": HOJA_ACTION_MUTE,
        "canonical": "貪吃狗！安靜",
        "suffixes": ["安靜", "閉嘴", "q"],
    },
    {
        "action": HOJA_ACTION_NEW_NOTEBOOK,
        "canonical": "貪吃狗！開始新旅程",
        "suffixes": ["開始新旅程", "新食記", "create"],
    },
    {
        "action": HOJA_ACTION_SHOW_CURRENT,
        "canonical": "貪吃狗！當前食記",
        "suffixes": ["當前食記"],
    },
    {
        "action": HOJA_ACTION_OPEN_CURRENT,
        "canonical": "貪吃狗！打開食記",
        "suffixes": ["打開食記", "打開當前食記", "open"],
    },
    {
        "action": HOJA_ACTION_CHANGE_CURRENT,
        "canonical": "貪吃狗！變更當前食記",
        "suffixes": ["變更當前食記", "變更食記", "change"],
    },
    {
        "action": HOJA_ACTION_CREATE_VOTE,
        "canonical": "貪吃狗！投票",
        "suffixes": ["投票"],
    },
]

SEMANTIC_COMMAND_HINTS = {
    HOJA_ACTION_SHOW_HELP: [
        "怎麼用", "如何用", "help", "使用說明", "教我用", "怎麼操作", "說明一下",
    ],
    HOJA_ACTION_OPEN_CURRENT: [
        "打開我的食記", "打開食記", "開食記", "看我的食記", "打開目前食記",
    ],
    HOJA_ACTION_NEW_NOTEBOOK: [
        "新食記", "建立新食記", "創建新食記", "開一本新食記",
    ],
    HOJA_ACTION_CHANGE_CURRENT: [
        "換食記", "切換食記", "切換", "變更食記", "改當前食記",
    ],
    HOJA_ACTION_CREATE_VOTE: [
        "投票", "開投票", "建立投票",
    ],
    HOJA_ACTION_ACTIVATE: [
        "啟動hoja", "啟動貪吃狗", "開始記錄", "開始回話",
    ],
    HOJA_ACTION_MUTE: [
        "安靜", "閉嘴", "先不要回", "先安靜",
    ],
}


def _get_group_name(line_bot_api, group_id: str) -> str:
    try:
        if not line_bot_api or not group_id:
            return ""
        summary = line_bot_api.get_group_summary(group_id)
        return str(getattr(summary, "group_name", "") or "").strip()
    except Exception as err:
        print(f"get_group_summary failed for {group_id}: {err}")
        return ""


def _get_db_connection():
    return psycopg2.connect(
        dbname=os.getenv("POSTGRES_DB", "hoja"),
        user=os.getenv("POSTGRES_USER", "postgres"),
        password=required_secret("POSTGRES_PASSWORD"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
    )


def _ensure_multi_select_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_multi_select_sessions (
                session_id TEXT PRIMARY KEY,
                payload JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _save_multi_select_state(session_id: str, payload: dict):
    conn = _get_db_connection()
    try:
        _ensure_multi_select_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hoja_multi_select_sessions (session_id, payload, created_at, updated_at)
                VALUES (%s, %s::jsonb, NOW(), NOW())
                ON CONFLICT (session_id) DO UPDATE SET
                    payload = EXCLUDED.payload,
                    updated_at = NOW()
                """,
                (session_id, json.dumps(payload, ensure_ascii=False)),
            )
        conn.commit()
    finally:
        conn.close()


def _get_multi_select_state(session_id: str):
    conn = _get_db_connection()
    try:
        _ensure_multi_select_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT payload FROM hoja_multi_select_sessions WHERE session_id = %s",
                (session_id,),
            )
            row = cur.fetchone()
            if not row:
                return None
            payload = row[0]
            if isinstance(payload, dict):
                return payload
            try:
                return json.loads(payload)
            except Exception:
                return None
    finally:
        conn.close()


def _delete_multi_select_state(session_id: str):
    conn = _get_db_connection()
    try:
        _ensure_multi_select_table(conn)
        with conn.cursor() as cur:
            cur.execute("DELETE FROM hoja_multi_select_sessions WHERE session_id = %s", (session_id,))
        conn.commit()
    finally:
        conn.close()


def _cleanup_multi_select_state_db():
    conn = _get_db_connection()
    try:
        _ensure_multi_select_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM hoja_multi_select_sessions WHERE updated_at < (NOW() - (%s || ' seconds')::interval)",
                (str(MULTI_SELECT_TTL_SECONDS),),
            )
        conn.commit()
    finally:
        conn.close()


def _ensure_pending_text_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_pending_text_sessions (
                session_id TEXT PRIMARY KEY,
                payload JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _save_pending_text_state(session_id: str, payload: dict):
    conn = _get_db_connection()
    try:
        _ensure_pending_text_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hoja_pending_text_sessions (session_id, payload, created_at, updated_at)
                VALUES (%s, %s::jsonb, NOW(), NOW())
                ON CONFLICT (session_id) DO UPDATE SET
                    payload = EXCLUDED.payload,
                    updated_at = NOW()
                """,
                (session_id, json.dumps(payload or {}, ensure_ascii=False)),
            )
        conn.commit()
    finally:
        conn.close()


def _get_pending_text_state(session_id: str):
    conn = _get_db_connection()
    try:
        _ensure_pending_text_table(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT payload FROM hoja_pending_text_sessions WHERE session_id = %s", (session_id,))
            row = cur.fetchone()
            if not row:
                return None
            payload = row[0]
            if isinstance(payload, dict):
                return payload
            try:
                return json.loads(payload)
            except Exception:
                return None
    finally:
        conn.close()


def _delete_pending_text_state(session_id: str):
    conn = _get_db_connection()
    try:
        _ensure_pending_text_table(conn)
        with conn.cursor() as cur:
            cur.execute("DELETE FROM hoja_pending_text_sessions WHERE session_id = %s", (session_id,))
        conn.commit()
    finally:
        conn.close()


def _purge_expired_place_type_confirmation_states():
    """Proactively remove a bounded batch of expired durable confirmations."""
    conn = None
    removed = 0
    try:
        conn = _get_db_connection()
        _ensure_pending_text_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """WITH expired AS (
                       SELECT ctid
                       FROM hoja_pending_text_sessions
                       WHERE payload ->> 'pending_kind' = 'place_type_confirmation'
                         AND created_at < NOW() - (%s * INTERVAL '1 second')
                       ORDER BY created_at
                       LIMIT %s
                   )
                   DELETE FROM hoja_pending_text_sessions AS sessions
                   USING expired
                   WHERE sessions.ctid = expired.ctid""",
                (PLACE_TYPE_CONFIRMATION_TTL_SECONDS, PLACE_TYPE_CONFIRMATION_PURGE_BATCH_SIZE),
            )
            removed = cur.rowcount
        conn.commit()
        return removed
    except Exception as err:
        # A cleanup outage must not prevent a newly-created confirmation from
        # being persisted; the next prompt or callback retries the purge.
        print(f"purge expired place type confirmations failed: {err}")
        return 0
    finally:
        if conn is not None:
            conn.close()


def _claim_place_type_confirmation_state(session_id: str, callback_context: dict):
    """Atomically consume one unexpired type-confirmation session.

    The delete happens before the shared import.  We deliberately do not
    restore a claim after an import error: the import may have committed before
    an error from legacy dual-write/audit, and replaying could duplicate it.
    """
    callback_context = callback_context if isinstance(callback_context, dict) else {}
    user_id = str(callback_context.get("user_id") or "").strip()
    actor_line_user_id = str(callback_context.get("actor_line_user_id") or "").strip()
    chat_type = str(callback_context.get("chat_type") or "").strip()
    chat_group_id = str(callback_context.get("chat_group_id") or "").strip()
    conn = _get_db_connection()
    try:
        _ensure_pending_text_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """DELETE FROM hoja_pending_text_sessions
                   WHERE session_id = %s
                     AND payload ->> 'pending_kind' = 'place_type_confirmation'
                     AND created_at < NOW() - (%s * INTERVAL '1 second')""",
                (session_id, PLACE_TYPE_CONFIRMATION_TTL_SECONDS),
            )
            cur.execute(
                """DELETE FROM hoja_pending_text_sessions
                   WHERE session_id = %s
                     AND payload ->> 'pending_kind' = 'place_type_confirmation'
                     AND created_at >= NOW() - (%s * INTERVAL '1 second')
                     AND COALESCE(payload ->> 'user_id', '') = %s
                     AND COALESCE(payload #>> '{log_context,actor_line_user_id}', '') = %s
                     AND COALESCE(payload #>> '{log_context,chat_type}', '') = %s
                     AND COALESCE(payload #>> '{log_context,chat_group_id}', '') = %s
                   RETURNING payload""",
                (
                    session_id,
                    PLACE_TYPE_CONFIRMATION_TTL_SECONDS,
                    user_id,
                    actor_line_user_id,
                    chat_type,
                    chat_group_id,
                ),
            )
            row = cur.fetchone()
        conn.commit()
        if not row:
            return None
        payload = row[0]
        if isinstance(payload, dict):
            return payload
        try:
            return json.loads(payload)
        except Exception:
            return None
    finally:
        conn.close()


def _cleanup_expired_place_type_confirmation_memory():
    now = time.time()
    expired = []
    for sid, state in PENDING_TEXT_STATE.items():
        if not isinstance(state, dict) or state.get("pending_kind") != "place_type_confirmation":
            continue
        try:
            is_expired = float(state.get("expires_at") or 0) <= now
        except (TypeError, ValueError):
            is_expired = True
        if is_expired:
            expired.append(sid)
    for sid in expired:
        PENDING_TEXT_STATE.pop(sid, None)


def _ensure_pending_notebook_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_pending_notebook_sessions (
                owner_key TEXT PRIMARY KEY,
                payload JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _save_pending_notebook_state(owner_key: str, payload: dict):
    conn = _get_db_connection()
    try:
        _ensure_pending_notebook_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hoja_pending_notebook_sessions (owner_key, payload, created_at, updated_at)
                VALUES (%s, %s::jsonb, NOW(), NOW())
                ON CONFLICT (owner_key) DO UPDATE SET
                    payload = EXCLUDED.payload,
                    updated_at = NOW()
                """,
                (owner_key, json.dumps(payload or {}, ensure_ascii=False)),
            )
        conn.commit()
    finally:
        conn.close()


def _get_pending_notebook_state(owner_key: str):
    conn = None
    try:
        conn = _get_db_connection()
        _ensure_pending_notebook_table(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT payload FROM hoja_pending_notebook_sessions WHERE owner_key = %s", (owner_key,))
            row = cur.fetchone()
            if not row:
                return None
            payload = row[0]
            if isinstance(payload, dict):
                return payload
            try:
                return json.loads(payload)
            except Exception:
                return None
    except Exception as err:
        print(f"get pending notebook state failed: {err}")
        return None
    finally:
        if conn is not None:
            conn.close()


def _delete_pending_notebook_state(owner_key: str):
    conn = _get_db_connection()
    try:
        _ensure_pending_notebook_table(conn)
        with conn.cursor() as cur:
            cur.execute("DELETE FROM hoja_pending_notebook_sessions WHERE owner_key = %s", (owner_key,))
        conn.commit()
    finally:
        conn.close()


def _ensure_recommendation_session_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_recommendation_sessions (
                owner_key TEXT PRIMARY KEY,
                payload JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _save_recommendation_session(owner_key: str, payload: dict):
    conn = _get_db_connection()
    try:
        _ensure_recommendation_session_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hoja_recommendation_sessions (owner_key, payload, created_at, updated_at)
                VALUES (%s, %s::jsonb, NOW(), NOW())
                ON CONFLICT (owner_key) DO UPDATE SET
                    payload = EXCLUDED.payload,
                    updated_at = NOW()
                """,
                (owner_key, json.dumps(payload or {}, ensure_ascii=False)),
            )
        conn.commit()
    finally:
        conn.close()


def _get_recommendation_session(owner_key: str):
    conn = _get_db_connection()
    try:
        _ensure_recommendation_session_table(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT payload FROM hoja_recommendation_sessions WHERE owner_key = %s", (owner_key,))
            row = cur.fetchone()
            if not row:
                return None
            payload = row[0]
            if isinstance(payload, dict):
                return payload
            try:
                return json.loads(payload)
            except Exception:
                return None
    finally:
        conn.close()


def _delete_recommendation_session(owner_key: str):
    conn = _get_db_connection()
    try:
        _ensure_recommendation_session_table(conn)
        with conn.cursor() as cur:
            cur.execute("DELETE FROM hoja_recommendation_sessions WHERE owner_key = %s", (owner_key,))
        conn.commit()
    finally:
        conn.close()


def _ensure_codex_review_queue_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_codex_review_queue (
                id BIGSERIAL PRIMARY KEY,
                line_user_id TEXT,
                source_url TEXT,
                platform TEXT,
                author TEXT,
                match_score DOUBLE PRECISION,
                payload JSONB NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _enqueue_codex_review(user_id: str, source_url: str, platform: str, author: str, payload: dict, match_score: float):
    conn = _get_db_connection()
    try:
        _ensure_codex_review_queue_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hoja_codex_review_queue (
                    line_user_id, source_url, platform, author, match_score, payload, status, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, 'queued', NOW(), NOW())
                """,
                (
                    str(user_id or ""),
                    str(source_url or ""),
                    str(platform or ""),
                    str(author or ""),
                    float(match_score or 0.0),
                    json.dumps(payload or {}, ensure_ascii=False),
                ),
            )
        conn.commit()
        return True
    except Exception as err:
        print(f"enqueue codex review failed: {err}")
        return False
    finally:
        conn.close()


def _ensure_group_reply_settings_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_group_reply_settings (
                group_id TEXT PRIMARY KEY,
                enabled BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _set_group_reply_enabled(group_id: str, enabled: bool):
    conn = _get_db_connection()
    try:
        _ensure_group_reply_settings_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hoja_group_reply_settings (group_id, enabled, created_at, updated_at)
                VALUES (%s, %s, NOW(), NOW())
                ON CONFLICT (group_id) DO UPDATE SET
                    enabled = EXCLUDED.enabled,
                    updated_at = NOW()
                """,
                (group_id, enabled),
            )
        conn.commit()
    finally:
        conn.close()


def _is_group_reply_enabled(group_id: str) -> bool:
    conn = _get_db_connection()
    try:
        _ensure_group_reply_settings_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT enabled FROM hoja_group_reply_settings WHERE group_id = %s",
                (group_id,),
            )
            row = cur.fetchone()
            if row is None:
                return True
            return bool(row[0])
    finally:
        conn.close()


def _ensure_global_config_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_global_config (
                config_key TEXT PRIMARY KEY,
                config_value TEXT,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _get_global_config_value(config_key: str, default: str = "") -> str:
    conn = _get_db_connection()
    try:
        _ensure_global_config_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT config_value FROM hoja_global_config WHERE config_key = %s",
                (str(config_key or "").strip(),),
            )
            row = cur.fetchone()
            if not row or row[0] is None:
                return str(default or "")
            return str(row[0]).strip()
    except Exception as err:
        print(f"get global config value failed: {err}")
        return str(default or "")
    finally:
        conn.close()


def _get_global_config_int(config_key: str, default: int) -> int:
    try:
        return int(_get_global_config_value(config_key, str(default)).strip() or str(default))
    except Exception:
        return int(default)


def _ensure_daily_quota_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_daily_quota_usage (
                usage_date DATE NOT NULL,
                line_user_id TEXT NOT NULL,
                usage_type TEXT NOT NULL,
                usage_count INTEGER NOT NULL DEFAULT 0,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (usage_date, line_user_id, usage_type)
            )
            """
        )
    conn.commit()


def _get_quota_subject_user_id(actor_line_user_id: str, user_id: str = "") -> str:
    candidate = str(actor_line_user_id or "").strip() or str(user_id or "").strip()
    if not re.fullmatch(r"U[a-fA-F0-9]{32}", candidate):
        return ""
    return candidate


def _is_daily_quota_limited_user(line_user_id: str) -> bool:
    subject_user_id = _get_quota_subject_user_id(line_user_id)
    if not subject_user_id:
        return False
    try:
        conn = _get_db_connection()
        try:
            if is_platinum_member(conn, subject_user_id) or is_new_user_unlimited(conn, subject_user_id):
                return False
        finally:
            conn.close()
        max_level = max(0, _get_global_config_int("daily_quota_max_level", DAILY_QUOTA_DEFAULT_MAX_LEVEL))
        if max_level <= 0:
            return False
        hoja_level = HugginManager().get_hoja_level(subject_user_id)
        return hoja_level > 0 and hoja_level < max_level
    except Exception as err:
        print(f"check daily quota limited user failed: {err}")
        return False


def _get_daily_quota_limit(usage_type: str) -> int:
    key = "daily_link_parse_limit" if usage_type == DAILY_QUOTA_USAGE_LINK else "daily_plain_text_limit"
    try:
        return max(0, _get_global_config_int(key, DAILY_QUOTA_DEFAULT_LIMIT))
    except Exception:
        return DAILY_QUOTA_DEFAULT_LIMIT


def _get_daily_quota_usage_count(line_user_id: str, usage_type: str) -> int:
    subject_user_id = _get_quota_subject_user_id(line_user_id)
    if not subject_user_id:
        return 0
    conn = _get_db_connection()
    try:
        _ensure_daily_quota_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT usage_count
                FROM hoja_daily_quota_usage
                WHERE usage_date = CURRENT_DATE
                  AND line_user_id = %s
                  AND usage_type = %s
                """,
                (subject_user_id, str(usage_type or "").strip()),
            )
            row = cur.fetchone()
            return int(row[0] or 0) if row else 0
    except Exception as err:
        print(f"get daily quota usage count failed: {err}")
        return 0
    finally:
        conn.close()


def _has_daily_quota_remaining(line_user_id: str, usage_type: str) -> bool:
    limit = _get_daily_quota_limit(usage_type)
    if limit <= 0:
        return False
    return _get_daily_quota_usage_count(line_user_id, usage_type) < limit


def _increment_daily_quota_usage(line_user_id: str, usage_type: str):
    subject_user_id = _get_quota_subject_user_id(line_user_id)
    if not subject_user_id:
        return
    conn = _get_db_connection()
    try:
        _ensure_daily_quota_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hoja_daily_quota_usage (
                    usage_date, line_user_id, usage_type, usage_count, created_at, updated_at
                )
                VALUES (CURRENT_DATE, %s, %s, 1, NOW(), NOW())
                ON CONFLICT (usage_date, line_user_id, usage_type) DO UPDATE SET
                    usage_count = hoja_daily_quota_usage.usage_count + 1,
                    updated_at = NOW()
                """,
                (subject_user_id, str(usage_type or "").strip()),
            )
        conn.commit()
    except Exception as err:
        print(f"increment daily quota usage failed: {err}")
    finally:
        conn.close()


def _should_block_for_daily_quota(line_user_id: str, usage_type: str) -> bool:
    if not _is_daily_quota_limited_user(line_user_id):
        return False
    return not _has_daily_quota_remaining(line_user_id, usage_type)


def _ensure_notebook_registry_table(conn):
    ensure_notebook_registry_table(conn)


def _ensure_notebook_members_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_notebook_members (
                notebook_id TEXT NOT NULL,
                line_user_id TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(notebook_id, line_user_id)
            )
            """
        )
    conn.commit()


def _ensure_event_log_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_event_logs (
                id BIGSERIAL PRIMARY KEY,
                actor_line_user_id TEXT,
                chat_type TEXT,
                chat_group_id TEXT,
                chat_name TEXT,
                notebook_id TEXT,
                source_table_name TEXT,
                platform TEXT,
                event_type TEXT NOT NULL,
                status TEXT,
                message TEXT,
                source_url TEXT,
                detail_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _build_event_log_context(user_id: str, source_type: str = "", group_id: str = "", group_name: str = "", actor_line_user_id: str = "") -> dict:
    context = {
        "actor_line_user_id": str(actor_line_user_id or "").strip(),
        "chat_type": str(source_type or "").strip() or "user",
        "chat_group_id": str(group_id or "").strip(),
        "chat_name": str(group_name or "").strip(),
        "notebook_id": "",
        "source_table_name": "",
    }
    try:
        notebook_id = _get_current_notebook_id(
            source_type=source_type,
            user_id=user_id,
            group_id=group_id,
            group_name=group_name,
        )
        notebook = _lookup_notebook_by_id(notebook_id) or {}
        context["notebook_id"] = str(notebook.get("notebook_id") or notebook_id or "").strip()
        context["source_table_name"] = str(notebook.get("source_table_name") or "").strip()
    except Exception as err:
        print(f"build event log context failed: {err}")
    return context


def _log_hoja_event(
    event_type: str,
    status: str = "",
    message: str = "",
    source_url: str = "",
    platform: str = "",
    context: dict | None = None,
    detail: dict | None = None,
):
    conn = None
    try:
        conn = _get_db_connection()
        _ensure_event_log_table(conn)
        payload = context or {}
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hoja_event_logs (
                    actor_line_user_id,
                    chat_type,
                    chat_group_id,
                    chat_name,
                    notebook_id,
                    source_table_name,
                    platform,
                    event_type,
                    status,
                    message,
                    source_url,
                    detail_json,
                    created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, NOW())
                """,
                (
                    str(payload.get("actor_line_user_id") or "").strip(),
                    str(payload.get("chat_type") or "").strip(),
                    str(payload.get("chat_group_id") or "").strip(),
                    str(payload.get("chat_name") or "").strip(),
                    str(payload.get("notebook_id") or "").strip(),
                    str(payload.get("source_table_name") or "").strip(),
                    str(platform or "").strip(),
                    str(event_type or "").strip(),
                    str(status or "").strip(),
                    str(message or "").strip(),
                    str(source_url or "").strip(),
                    json.dumps(detail or {}, ensure_ascii=False),
                ),
            )
        conn.commit()
    except Exception as err:
        print(f"log hoja event failed: {err}")
    finally:
        if conn is not None:
            conn.close()


def _ensure_current_notebook_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_current_notebooks (
                owner_key TEXT PRIMARY KEY,
                notebook_id TEXT NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()



def _upsert_personal_notebook(line_user_id: str):
    notebook_id = f"personal:{line_user_id}"
    table_name = _safe_table_id(line_user_id)
    conn = _get_db_connection()
    try:
        _ensure_notebook_registry_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hoja_notebooks (
                    notebook_id, notebook_name, notebook_type,
                    owner_user_id, source_table_name, created_at, updated_at
                )
                VALUES (%s, %s, 'personal', %s, %s, NOW(), NOW())
                ON CONFLICT (notebook_id) DO UPDATE SET
                    source_table_name = EXCLUDED.source_table_name,
                    updated_at = NOW()
                """,
                (notebook_id, "我的食記", line_user_id, table_name),
            )
        conn.commit()
    finally:
        conn.close()
    return table_name


def _upsert_group_notebook(group_id: str, group_name: str = ""):
    table_name = _safe_table_id(group_id, prefix="g_")
    notebook_id = f"group:{group_id}"
    conn = _get_db_connection()
    try:
        _ensure_notebook_registry_table(conn)
        _ensure_notebook_members_table(conn)
        with conn.cursor() as cur:
            notebook_name = str(group_name or "").strip() or f"群組 {group_id[-6:]}"
            cur.execute(
                """
                INSERT INTO hoja_notebooks (
                    notebook_id, notebook_name, notebook_type,
                    owner_group_id, source_table_name, created_at, updated_at
                )
                VALUES (%s, %s, 'group', %s, %s, NOW(), NOW())
                ON CONFLICT (notebook_id) DO UPDATE SET
                    notebook_name = EXCLUDED.notebook_name,
                    source_table_name = EXCLUDED.source_table_name,
                    updated_at = NOW()
                """,
                (notebook_id, notebook_name, group_id, table_name),
            )
        conn.commit()
    finally:
        conn.close()
    return table_name


def _ensure_notebook_table_exists(table_name: str):
    dbm = DatabaseManager(table_name)
    try:
        dbm.check_and_create_table()
    finally:
        dbm.close()


def _current_notebook_owner_key(source_type: str, user_id: str, group_id: str = "") -> str:
    if source_type == "group" and group_id:
        return f"group:{group_id}"
    return f"user:{user_id}"


def _get_default_notebook_id(source_type: str, user_id: str, group_id: str = "") -> str:
    if source_type == "group" and group_id:
        return f"group:{group_id}"
    return f"personal:{user_id}"


def _set_current_notebook(owner_key: str, notebook_id: str):
    conn = _get_db_connection()
    try:
        _ensure_current_notebook_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hoja_current_notebooks (owner_key, notebook_id, updated_at)
                VALUES (%s, %s, NOW())
                ON CONFLICT (owner_key) DO UPDATE SET
                    notebook_id = EXCLUDED.notebook_id,
                    updated_at = NOW()
                """,
                (owner_key, notebook_id),
            )
        conn.commit()
    finally:
        conn.close()


def _get_current_notebook_id(source_type: str, user_id: str, group_id: str = "", group_name: str = "") -> str:
    default_id = _get_default_notebook_id(source_type, user_id, group_id)
    if source_type == "group" and group_id:
        _ensure_notebook_table_exists(_upsert_group_notebook(group_id, group_name=group_name))
    else:
        _ensure_notebook_table_exists(_upsert_personal_notebook(user_id))

    owner_key = _current_notebook_owner_key(source_type, user_id, group_id)
    conn = _get_db_connection()
    try:
        _ensure_current_notebook_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT notebook_id FROM hoja_current_notebooks WHERE owner_key = %s",
                (owner_key,),
            )
            row = cur.fetchone()
            notebook_id = str(row[0]).strip() if row and row[0] else default_id
    finally:
        conn.close()

    if not notebook_id:
        notebook_id = default_id
    conn = _get_db_connection()
    try:
        require_access(conn, user_id, notebook_id,
                       trusted_group_id=group_id if source_type == "group" else "")
    finally:
        conn.close()
    if notebook_id == default_id:
        _set_current_notebook(owner_key, notebook_id)
    return notebook_id


def _lookup_notebook_by_id(notebook_id: str):
    conn = _get_db_connection()
    try:
        _ensure_notebook_registry_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT notebook_id, notebook_name, notebook_type, owner_user_id, owner_group_id, source_table_name
                FROM hoja_notebooks
                WHERE notebook_id = %s
                """,
                (notebook_id,),
            )
            row = cur.fetchone()
            if not row:
                return None
            return {
                "notebook_id": row[0],
                "notebook_name": row[1],
                "notebook_type": row[2],
                "owner_user_id": row[3],
                "owner_group_id": row[4],
                "source_table_name": row[5],
            }
    finally:
        conn.close()


# LINE 的 uri action label 上限 20 字
FLEX_BUTTON_LABEL_MAX = 20


def _notebook_display_name(notebook_id: str) -> str:
    notebook = _lookup_notebook_by_id(str(notebook_id or "").strip())
    if not notebook:
        return ""
    return str(notebook.get("notebook_name") or "").strip()


def _journal_button_label(notebook_name: str) -> str:
    """食記按鈕文案：在<食記名>中瀏覽。

    食記名是使用者自訂的，長度不可控，超過 LINE 的 20 字上限就截斷名稱本身，
    保留「在…中瀏覽」的句型，讓按鈕仍然讀得懂。
    """
    name = str(notebook_name or "").strip()
    if not name:
        return "在食記中瀏覽"
    label = f"在{name}中瀏覽"
    if len(label) <= FLEX_BUTTON_LABEL_MAX:
        return label
    budget = FLEX_BUTTON_LABEL_MAX - len("在…中瀏覽")
    return f"在{name[:budget]}…中瀏覽"


def _list_selectable_notebooks(source_type: str, user_id: str, group_id: str = "", group_name: str = ""):
    if source_type == "group" and group_id:
        _ensure_notebook_table_exists(_upsert_group_notebook(group_id, group_name=group_name))
    else:
        _ensure_notebook_table_exists(_upsert_personal_notebook(user_id))
    conn = _get_db_connection()
    try:
        if source_type == "group" and group_id:
            # This context is supplied only by a signature-verified LINE event.
            from psycopg2.extras import RealDictCursor
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT * FROM hoja_notebooks WHERE notebook_type='group' AND owner_group_id=%s ORDER BY notebook_name, notebook_id", (group_id,))
                return cur.fetchall()
        return authorized_notebooks(conn, user_id)
    finally:
        conn.close()


def _sync_group_notebook_members(group_id, notebook_id, reason, api=None, joined_ids=None):
    conn = _get_db_connection()
    try:
        count = sync_group_notebook(conn, api or LineBotApi(LINE_CHANNEL_ACCESS_TOKEN),
                                    group_id, notebook_id, reason, joined_ids=joined_ids)
        conn.commit()
        return count
    finally:
        conn.close()


def _build_unique_notebook_name_for_chat(source_type: str, user_id: str, desired_name: str, group_id: str = "") -> str:
    base_name = str(desired_name or "").strip()
    if not base_name:
        raise ValueError("notebook name is required")

    conn = _get_db_connection()
    try:
        _ensure_notebook_registry_table(conn)
        with conn.cursor() as cur:
            if source_type == "group" and group_id:
                cur.execute(
                    """
                    SELECT notebook_name
                    FROM hoja_notebooks
                    WHERE notebook_type = 'group' AND owner_group_id = %s
                    """,
                    (group_id,),
                )
            else:
                cur.execute(
                    """
                    SELECT notebook_name
                    FROM hoja_notebooks
                    WHERE notebook_type = 'personal' AND owner_user_id = %s
                    """,
                    (user_id,),
                )
            rows = cur.fetchall() or []
    finally:
        conn.close()

    existing = {str(row[0] or "").strip() for row in rows if str(row[0] or "").strip()}
    if base_name not in existing:
        return base_name

    idx = 2
    while True:
        candidate = f"{base_name} {idx}"
        if candidate not in existing:
            return candidate
        idx += 1


def _create_new_notebook_for_chat(source_type: str, user_id: str, desired_name: str, group_id: str = "", group_name: str = "", member_line_user_id: str = ""):
    suffix = uuid.uuid4().hex[:8]
    notebook_name = _build_unique_notebook_name_for_chat(source_type, user_id, desired_name, group_id=group_id)
    conn = _get_db_connection()
    try:
        _ensure_notebook_registry_table(conn)
        _ensure_notebook_members_table(conn)
        with conn.cursor() as cur:
            if source_type == "group" and group_id:
                notebook_id = f"group:{group_id}:{suffix}"
                table_name = _safe_table_id(f"{group_id}_{suffix}", prefix="g_")
                cur.execute(
                    """
                    INSERT INTO hoja_notebooks (
                        notebook_id, notebook_name, notebook_type,
                        owner_group_id, source_table_name, created_at, updated_at
                    )
                    VALUES (%s, %s, 'group', %s, %s, NOW(), NOW())
                    """,
                    (notebook_id, notebook_name, group_id, table_name),
                )
            else:
                notebook_id = f"personal:{user_id}:{suffix}"
                table_name = _safe_table_id(f"{user_id}_{suffix}")
                cur.execute(
                    """
                    INSERT INTO hoja_notebooks (
                        notebook_id, notebook_name, notebook_type,
                        owner_user_id, source_table_name, created_at, updated_at
                    )
                    VALUES (%s, %s, 'personal', %s, %s, NOW(), NOW())
                    """,
                    (notebook_id, notebook_name, user_id, table_name),
                )
        if source_type == "group" and group_id and member_line_user_id:
            grant_member(conn, notebook_id, member_line_user_id, "group_notebook_set", group_id)
        conn.commit()
    finally:
        conn.close()

    _ensure_notebook_table_exists(table_name)
    if source_type == "group" and group_id:
        _sync_group_notebook_members(group_id, notebook_id, "group_notebook_set")
    _set_current_notebook(_current_notebook_owner_key(source_type, user_id, group_id), notebook_id)
    return _lookup_notebook_by_id(notebook_id)


def _resolve_storage_table_for_write(target_id: str) -> str:
    raw_target = str(target_id or "").strip()
    if not raw_target:
        return raw_target

    conn = _get_db_connection()
    try:
        _ensure_notebook_registry_table(conn)
        _ensure_current_notebook_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT notebook_id, owner_group_id
                FROM hoja_notebooks
                WHERE source_table_name = %s AND notebook_type = 'group'
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (raw_target,),
            )
            group_row = cur.fetchone()
            if group_row and group_row[1]:
                owner_key = f"group:{str(group_row[1]).strip()}"
                cur.execute(
                    "SELECT notebook_id FROM hoja_current_notebooks WHERE owner_key = %s",
                    (owner_key,),
                )
                current_row = cur.fetchone()
                notebook_id = str(current_row[0]).strip() if current_row and current_row[0] else str(group_row[0]).strip()
                require_access(conn, "", notebook_id, trusted_group_id=str(group_row[1] or ""))
                cur.execute("SELECT source_table_name FROM hoja_notebooks WHERE notebook_id = %s", (notebook_id,))
                table_row = cur.fetchone()
                if table_row and table_row[0]:
                    return str(table_row[0]).strip()
                return raw_target

            cur.execute(
                """
                SELECT notebook_id, source_table_name
                FROM hoja_notebooks
                WHERE notebook_type = 'personal' AND owner_user_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (raw_target,),
            )
            personal_row = cur.fetchone()
            default_notebook_id = str(personal_row[0]).strip() if personal_row and personal_row[0] else f"personal:{raw_target}"
            default_source_table = str(personal_row[1]).strip() if personal_row and personal_row[1] else _safe_table_id(raw_target)
            owner_key = f"user:{raw_target}"
            cur.execute("SELECT notebook_id FROM hoja_current_notebooks WHERE owner_key = %s", (owner_key,))
            current_row = cur.fetchone()
            notebook_id = str(current_row[0]).strip() if current_row and current_row[0] else default_notebook_id
            require_access(conn, raw_target, notebook_id)
            cur.execute("SELECT source_table_name FROM hoja_notebooks WHERE notebook_id = %s", (notebook_id,))
            table_row = cur.fetchone()
            if table_row and table_row[0]:
                return str(table_row[0]).strip()
            return default_source_table
    finally:
        conn.close()


# # Connect to your PostgreSQL database
# postgre_conn = psycopg2.connect(
#     dbname="hoja", 
#     user="postgres", 
#     password="hoja",
#     host="127.0.0.1"
# )


# def check_and_create_table(user_id):
#     # Connect to your PostgreSQL database
#     conn = psycopg2.connect(
#         dbname="demo", 
#         user="postgres", 
#         password="hoja", #hoja
#         host="127.0.0.1"
#     )

#     # Create a cursor to execute commands
#     cur = conn.cursor()

#     # Check if the table exists
#     cur.execute(
#         "SELECT EXISTS ("
#         "SELECT FROM pg_tables WHERE schemaname = 'public' AND tablename = %s);", 
#         (user_id,)
#     )

#     exists = cur.fetchone()[0]

#     # If the table does not exist, create it
#     if not exists:
#         cur.execute(
#             sql.SQL("CREATE TABLE {} (id SERIAL PRIMARY KEY, message TEXT);").format(
#                 sql.Identifier(user_id)
#             )
#         )
#         print(f"Table {user_id} created.")
#     else:
#         print(f"Table {user_id} already exists.")

#     # Commit the transaction and close the connection
#     conn.commit()
#     cur.close()
#     conn.close()

# def send_flex_message(reply_token):
#     flex_message = FlexSendMessage(
#         alt_text='超連結訊息',
#         contents={
#           "type": "bubble",
#           "body": {
#             "type": "box",
#             "layout": "vertical",
#             "contents": [
#               {
#                 "type": "text",
#                 "text": "歡迎訪問我們的網站",
#                 "weight": "bold",
#                 "size": "md"
#               },
#               {
#                 "type": "button",
#                 "style": "link",
#                 "height": "sm",
#                 "action": {
#                   "type": "uri",
#                   "label": "點擊這裡",
#                   "uri": "https://example.com"
#                 }
#               }
#             ]
#           }
#         }
#     )
#     line_bot_api.reply_message(reply_token, flex_message)

def _legacy_mirror_table(conn, notebook_id, target_id):
    """Return the legacy table a Recorder import must mirror into, or "" to skip.

    Storage-version-1 notebooks are still read from their legacy table by the
    web map and detail pages, so they always mirror (see
    hoja_web_app/docs/normalized-place-rollout.md).  Version 2 reads normalized
    storage and mirrors only when HOJA_PLACE_DUAL_WRITE forces it.
    """
    force = os.getenv("HOJA_PLACE_DUAL_WRITE", "false").strip().lower() == "true"
    with conn.cursor() as cur:
        cur.execute(
            "SELECT source_table_name, storage_version FROM hoja_notebooks WHERE notebook_id = %s",
            (notebook_id,),
        )
        row = cur.fetchone()
    if row is None:
        return _resolve_storage_table_for_write(target_id)
    source_table, storage_version = row
    if str(storage_version) == "2" and not force:
        return ""
    return str(source_table or "").strip() or _resolve_storage_table_for_write(target_id)


def handle_database_operations(
    userId,
    gpt_reply_json,
    log_context=None,
    log_platform="",
    source_url="",
    requested_type=None,
    source_place_key="",
):
    """Persist one Recorder result through normalized storage, then optional legacy."""
    normalized_conn = None
    db_manager = None
    context = log_context or {}
    notebook_id = str(context.get("notebook_id") or "").strip()
    if not notebook_id:
        if str(userId).startswith("g_"):
            raise ValueError("group place writes require an explicit canonical notebook_id")
        notebook_id = f"personal:{userId}"
    actor_user_id = str(context.get("actor_line_user_id") or userId).strip()
    original_source_url = str(
        source_url
        or (gpt_reply_json or {}).get("貼文連結")
        or (gpt_reply_json or {}).get("gmap_link")
        or ""
    ).strip()
    try:
        normalized_conn = _get_db_connection()
        require_access(normalized_conn, actor_user_id, notebook_id,
                       trusted_group_id=str(context.get("chat_group_id") or "") if context.get("chat_type") == "group" else "")
        place_import_service = create_place_import_service(normalized_conn)
        result = place_import_service.import_place(
            ImportRequest(
                notebook_id=notebook_id,
                actor_user_id=actor_user_id,
                source_url=original_source_url,
                candidate=candidate_from_recorder_payload(gpt_reply_json or {}),
                requested_type=requested_type,
                source_place_key=str(source_place_key or ""),
            )
        )

        target_table = _legacy_mirror_table(normalized_conn, notebook_id, str(userId))
        if target_table:
            db_manager = DatabaseManager(str(target_table))
            db_manager.check_and_create_table()
            # A re-shared place is a normalized duplicate but may still be
            # missing from the legacy table, so dedupe on the legacy row id.
            if not db_manager.has_location_id(payload_location_id(gpt_reply_json or {})):
                db_manager.insert_data_into_db(gpt_reply_json)

        _log_hoja_event(
            event_type="shared_write_success",
            status="success",
            message=str((gpt_reply_json or {}).get("店家名稱") or "寫入成功"),
            source_url=source_url or str((gpt_reply_json or {}).get("貼文連結") or ""),
            platform=log_platform,
            context=log_context,
            detail={
                "shop_name": str((gpt_reply_json or {}).get("店家名稱") or "").strip(),
                "shop_address": str((gpt_reply_json or {}).get("店家地址") or "").strip(),
            },
        )
        return result
    except Exception as err:
        _log_hoja_event(
            event_type="shared_write_failed",
            status="failed",
            message=str(err),
            source_url=source_url or str((gpt_reply_json or {}).get("貼文連結") or ""),
            platform=log_platform,
            context=log_context,
            detail={
                "shop_name": str((gpt_reply_json or {}).get("店家名稱") or "").strip(),
                "shop_address": str((gpt_reply_json or {}).get("店家地址") or "").strip(),
            },
        )
        raise
    finally:
        if db_manager is not None:
            db_manager.close()
        if normalized_conn is not None:
            normalized_conn.close()


def _parse_float_or_none(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _prefetch_parking_cache_for_reply(target_id, reply_payload):
    target_table = _resolve_storage_table_for_write(str(target_id))
    location_id = str((reply_payload or {}).get("location_id") or "").strip()
    lat = _parse_float_or_none((reply_payload or {}).get("地圖經度"))
    lng = _parse_float_or_none((reply_payload or {}).get("地圖緯度"))
    if not target_table or not location_id or lat is None or lng is None:
        return

    try:
        lots = fetch_nearby_parking_lots(lat, lng, radius=500, mode="all")
        db_manager = DatabaseManager(str(target_table))
        try:
            db_manager.check_and_create_table()
            updated_rows = 0
            for _ in range(8):
                updated_rows = db_manager.update_parking_cache(location_id, lots)
                if updated_rows:
                    break
                time.sleep(0.5)
            print(f"parking-prefetch target={target_table} location_id={location_id} rows={updated_rows} lots={len(lots)}")
        finally:
            db_manager.close()
    except Exception as err:
        print(f"parking-prefetch failed: {err}")


def _push_async_super_bad_warning(line_bot_api, push_target, base_reply, google_strategy=None):
    if not line_bot_api or not push_target:
        return
    target = str((base_reply or {}).get("super_bad_target") or (base_reply or {}).get("gmap_link") or "").strip()
    if not target:
        return

    try:
        geo_manager = GeoManager()
        strategy = _resolve_google_strategy(google_strategy)
        payload = dict(base_reply or {})
        parsed_target = urlparse(target)
        if parsed_target.scheme in {"http", "https"} and parsed_target.netloc:
            google_meta = geo_manager.get_restaurant_from_google_map_link(
                target,
                strategy=strategy,
                attach_super_bad=True,
            )
        else:
            google_meta = geo_manager.enrich_restaurant_with_google(
                shop_name=str(payload.get("shop_name") or payload.get("店家名稱") or "").strip(),
                address=str(payload.get("店家地址") or payload.get("google_address") or "").strip(),
                strategy=strategy,
                attach_super_bad=True,
            )
        payload.update(
            {
                "shop_name": google_meta.get("shop_name") or payload.get("shop_name", ""),
                "Google星等": google_meta.get("rating", payload.get("Google星等", "")),
                "google_rating": google_meta.get("rating", payload.get("google_rating", "")),
                "google_bad_review": google_meta.get("bad_review", payload.get("google_bad_review", "")),
                "super_bad_review": google_meta.get("super_bad_review", ""),
                "super_bad_reason": google_meta.get("super_bad_reason", ""),
                "super_bad_category": google_meta.get("super_bad_category", "none"),
                "super_bad_score": google_meta.get("super_bad_score", 0),
                "super_bad_count": google_meta.get("super_bad_count", 0),
                "google_review_suspicion_score": google_meta.get("review_suspicion_score", 0),
                "google_review_suspicion_level": google_meta.get("review_suspicion_level", ""),
                "google_review_suspicion_reasons": google_meta.get("review_suspicion_reasons", []),
            }
        )
        has_deep_signal = (
            not _is_unknown_value(payload.get("super_bad_review"))
            or _safe_int(payload.get("google_review_suspicion_score", 0)) >= 3
        )
        if not has_deep_signal:
            return
        warning = _build_super_bad_reply(payload)
        if warning:
            line_bot_api.push_message(push_target, warning)
    except Exception as err:
        print(f"async super bad warning failed: {err}")


def _should_defer_super_bad_scan(google_meta):
    enabled = str(os.getenv("HOJA_SUPER_BAD_ENABLED", "0")).strip().lower() in {"1", "true", "yes", "on"}
    summary = str((google_meta or {}).get("google_gemini_summary") or "").strip()
    scraper_dir = str(os.getenv("HOJA_GOOGLE_REVIEWS_SCRAPER_DIR", "")).strip()
    return bool(enabled and scraper_dir and not summary)


def _is_unknown_value(value):
    text = str(value).strip().lower() if value is not None else ""
    return text in {"", "unknown", "未知", "不知道", "none", "null"}


def _norm_compare_text(value):
    s = str(value or "").strip().lower()
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", s)
    return s


def _looks_like_author_profile_name(shop_name, author, text_to_check=""):
    sn = _norm_compare_text(shop_name)
    an = _norm_compare_text(author)
    if not sn or not an:
        return False
    if len(an) < 5:
        return False
    if an in sn or sn in an:
        return True

    # 常見英文品牌詞拆解（如 dailyeater）
    an2 = an.replace('daily', '').replace('eater', '')
    sn2 = sn.replace('daily', '').replace('eater', '')
    if an2 and sn2 and (an2 in sn2 or sn2 in an2):
        return True

    # 若 shop 很短，且內文同時出現「中文名 + 英文作者名」的版權/署名片段，視為作者品牌別名
    txt = str(text_to_check or "").lower()
    if len(sn) <= 3 and ("copyright" in txt or "版權" in txt):
        if re.search(r"日嚐\s*daily\s*eater", str(text_to_check or ""), flags=re.IGNORECASE):
            if "dailyeater" in an:
                return True
    return False


def _is_bad_shop_candidate(name):
    s = str(name or "").strip()
    if not s:
        return True
    if len(s) > 36:
        return True
    if re.search(r"(營業時間|地址|電話|推薦|好吃|好喝|分鐘|服務費|copyright|版權)", s, flags=re.IGNORECASE):
        return True
    if re.search(r"\d{1,2}:\d{2}", s):
        return True
    if s.startswith(("#", "📍", "👣", "🕒", "☎")):
        return True
    return False


def _extract_shop_name_candidates_from_text(text, max_count=8):
    raw = str(text or "").strip()
    if not raw:
        return []

    lines = [ln.strip() for ln in re.split(r"[\n\r]+", raw) if ln.strip()]
    if not lines:
        return []

    # 候選打分：分數越高越優先
    scored = []
    seen = set()

    def _clean_candidate(s):
        x = str(s or "").strip()
        x = re.sub(r"^[#@]\S+\s*", "", x).strip()
        x = re.sub(r"^[\-–—]\s*", "", x).strip()
        x = re.sub(r"(今日|今天)$", "", x).strip()
        x = re.sub(r"\s{2,}", " ", x)
        return x

    def _push(name, score, source):
        n = _clean_candidate(name)
        if not n:
            return
        if len(n) < 2 or len(n) > 80:
            return
        if re.search(r"https?://", n, flags=re.IGNORECASE):
            return
        key = n.lower()
        if key in seen:
            return
        seen.add(key)
        scored.append((float(score), n, source))

    # 規則 1：結構化標記優先（🏠 / 店名 / 店家 / 餐廳 / 門市）
    marker_re = re.compile(r"^(?:🏠|店名[:：]?|店家[:：]?|餐廳[:：]?|門市[:：]?)(.+)$")
    for i, line in enumerate(lines[:40]):
        m = marker_re.match(line)
        if m:
            c = m.group(1).strip()
            c = c.split("｜", 1)[0].split("|", 1)[0].strip()
            _push(c, 1.00, f"marker:{i}")

    # 規則 2/3：地址或電話鄰近反推（往上 1~3 行）
    addr_re = re.compile(r"(台北|臺北|新北|桃園|台中|臺中|台南|臺南|高雄|新竹|苗栗|彰化|雲林|嘉義|屏東|宜蘭|花蓮|台東|臺東).*(路|街|段|巷|弄).*(號)")
    phone_re = re.compile(r"(☎|電話|tel|\b0\d{1,2}[-\s]?\d{3,4}[-\s]?\d{3,4}\b)", re.IGNORECASE)
    for i, line in enumerate(lines[:60]):
        if addr_re.search(line) or phone_re.search(line):
            for back in (1, 2, 3):
                j = i - back
                if j < 0:
                    continue
                cand = lines[j]
                if len(cand) > 80:
                    continue
                if any(k in cand for k in ["推薦", "評論", "好吃", "好喝", "招牌"]):
                    continue
                cand = cand.split("｜", 1)[0].split("|", 1)[0].strip()
                _push(cand, 0.88 - back * 0.05, f"nearby:{i}-{j}")

    # 規則 4：一般 caption 候選（含 likes/comments 冒號後）
    splitters = ["｜", "|", " - ", "—", "–", ":"]
    for i, line in enumerate(lines[:20]):
        work = line.strip()
        if re.search(r"\blikes?\b|\bcomments?\b", work, flags=re.IGNORECASE) and ":" in work:
            work = work.split(":", 1)[1].strip()
        for sp in splitters:
            if sp in work:
                work = work.split(sp, 1)[0].strip()
        work = re.sub(r"\b\d[\d,]*\s*likes?\b", "", work, flags=re.IGNORECASE).strip()
        work = re.sub(r"\b\d[\d,]*\s*comments?\b", "", work, flags=re.IGNORECASE).strip()
        work = re.sub(r"\bon\s+instagram\b.*$", "", work, flags=re.IGNORECASE).strip()
        _push(work, 0.60, f"caption:{i}")

    # 規則 5：hashtag 允許（但低權重，不會被一票否決）
    tags = re.findall(r"#([\w\u4e00-\u9fff]{2,30})", raw)
    for t in tags[:10]:
        _push(t, 0.50, "hashtag")

    scored.sort(key=lambda x: x[0], reverse=True)
    return [name for _score, name, _src in scored[:max_count]]


def _recover_shop_from_text_with_google(text_to_check, google_strategy=None, geo_manager=None, platform_name="", user_id=""):
    # 僅在 IG 等短貼文來源啟用，避免多餐廳 blog 被誤判成單店
    platform = str(platform_name or "").strip().lower()
    if platform not in {"instagram", "ig"}:
        return None
    candidates = _extract_shop_name_candidates_from_text(text_to_check)
    if not candidates:
        return None

    geo = geo_manager or GeoManager()
    strategy = _resolve_google_strategy(google_strategy)
    for name in candidates:
        try:
            meta = geo.enrich_restaurant_with_google(
                shop_name=name, address="", strategy=strategy,
                match_context={"caption": str(text_to_check), "shop_name": name, "address": "", "line_user_id": user_id},
            )
        except Exception as err:
            print(f"shop recovery google lookup failed: {err}")
            continue
        if not isinstance(meta, dict):
            continue
        found_name = str(meta.get("shop_name", "")).strip()
        found_addr = str(meta.get("google_address", "")).strip()
        if (_is_unknown_value(found_name) or _is_unknown_value(found_addr)
                or meta.get("_google_match_status") != "selected"):
            continue
        return {
            "shop_name": found_name,
            "shop_addr": found_addr,
            "google_meta": meta,
            "source_candidate": name,
        }

    return None

REVIEW_MAX_LEN = 120
MATCH_CONFIDENCE_THRESHOLD = float(os.getenv("MATCH_CONFIDENCE_THRESHOLD", "0.90"))
MULTI_SELECT_STATE = {}
MULTI_SELECT_TTL_SECONDS = 1800
PENDING_TEXT_STATE = {}
NAME_LIKE_CACHE = {}


def _extract_match_score(meta):
    try:
        return float((meta or {}).get("_match_score", 0) or 0)
    except Exception:
        return 0.0


def _needs_codex_review(meta):
    score = _extract_match_score(meta)
    return score < MATCH_CONFIDENCE_THRESHOLD, score


def _limit_review_length(text, limit=REVIEW_MAX_LEN):
    normalized = str(text or "").strip()
    if len(normalized) <= limit:
        return normalized
    if limit <= 3:
        return normalized[:limit]
    return normalized[: limit - 3] + "..."


def _fit_review_sentence_no_truncate(ig_comment, rating, good_review, bad_review, limit=REVIEW_MAX_LEN):
    ig = str(ig_comment or "不知道").strip()
    good = str(good_review or "不知道").strip()
    bad = str(bad_review or "不知道").strip()

    candidates = [
        f"這間店整體吃下來，{ig}；常被稱讚的是{good}，常見抱怨則是{bad}。",
        f"從IG到Google的回饋看來，{ig}；亮點多在{good}，但{bad}也被反覆提到。",
        f"整體風味與體驗來看，{ig}；好評集中在{good}，負評多提{bad}。",
        f"以美食評論角度看，{ig}；優點在{good}，需要留意的是{bad}。",
    ]

    for text in candidates:
        text = str(text).strip()
        if len(text) <= limit:
            return text

    # 最後保底：不做截斷，改成短句摘要（保留核心訊息）
    short_ig = "風味討喜、值得一試" if _is_unknown_value(ig) else ig[:24]
    short_good = "香氣與口感表現亮眼" if _is_unknown_value(good) else good[:16]
    short_bad = "尖峰時段等候較久" if _is_unknown_value(bad) else bad[:16]
    final = f"入口層次不錯，{short_ig}；亮點在{short_good}，但{short_bad}。"

    # 仍超長時，改固定極短模板（不是截斷原句）
    if len(final) > limit:
        final = "整體表現有記憶點，風味可期但仍有可優化之處。"
    return final


def _build_structured_summary(data):
    name = data.get("店家名稱", "不知道")
    source_name = data.get("原文店家名稱", "")
    google_name = data.get("Google店家名稱", "")
    address = data.get("店家地址", "不知道")
    review = data.get("評語", "不知道")
    recomm = data.get("推薦餐點", "不知道")
    rating = data.get("Google星等", data.get("rating", "不知道"))
    summary = f"1.店家名稱: {name}\n"
    if source_name and not _is_unknown_value(source_name) and str(source_name).strip() != str(name).strip():
        summary += f"原文店名: {source_name}\n"
    if google_name and not _is_unknown_value(google_name) and str(google_name).strip() != str(name).strip():
        summary += f"Google店名: {google_name}\n"
    summary += f"2.店家地址: {address}\n"
    summary += f"3.評語: {review}\n"
    summary += "4.推薦餐點:\n"
    summary += f"- {recomm}\n"
    summary += f"5.Google星等: {rating}\n"
    return summary


def _normalize_original_review(review, limit=120):
    text = re.sub(r"\s+", " ", str(review or "")).strip()
    if not text or _is_unknown_value(text):
        return ""
    for prefix in ("綜合評語：", "總結："):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    if len(text) <= limit:
        return text
    shortened = text[:limit].rstrip("，、；：,.!！?？ ")
    cut_positions = [shortened.rfind(sep) for sep in ("。", "！", "？", "；", "，", ".", "!", "?", ";", ",")]
    best_cut = max(cut_positions) if cut_positions else -1
    if best_cut >= max(12, limit // 3):
        shortened = shortened[: best_cut + 1].strip()
    return shortened or text[:limit].strip()


_REVIEW_BANNED_PREFIXES = ("綜合評語：", "總結：")
_REVIEW_BANNED_TERMS = ("汪", "本狗勾")
_REVIEW_GENERIC_PHRASES = (
    "值得一試",
    "整體表現很不錯",
    "餐點好吃",
    "非常推薦",
    "整體表現不錯",
)
_REVIEW_FLAVOR_HINTS = ("濃", "清爽", "酸", "辣", "香", "脆", "滑", "甜", "鹹", "湯底", "口感", "鮮")
_REVIEW_FEATURE_HINTS = ("主打", "特色", "招牌", "套餐", "優惠", "限時", "買一送一", "加購", "記憶點", "適合")
_REVIEW_ABSTRACT_PHRASES = ("生活美學", "悠閒時光", "日常律動感", "質感滿滿", "儀式感", "氛圍拉滿")
_REVIEW_CONCRETE_FOOD_HINTS = (
    "雞肉", "海鮮", "豬", "牛", "排骨", "梅干", "酸菜", "鍋", "湯", "麵", "飯", "甜點", "吐司", "拼盤", "早午餐"
)


def _review_needs_tanchigou_rewrite(text: str) -> bool:
    review = str(text or "").strip()
    if not review or _is_unknown_value(review):
        return True
    if review.startswith(_REVIEW_BANNED_PREFIXES):
        return True
    if any(term in review for term in _REVIEW_BANNED_TERMS):
        return True
    ascii_letters = sum(ch.isascii() and ch.isalpha() for ch in review)
    if ascii_letters > max(12, len(review) // 3):
        return True
    if any(phrase in review for phrase in _REVIEW_GENERIC_PHRASES):
        has_hint = any(token in review for token in (_REVIEW_FLAVOR_HINTS + _REVIEW_FEATURE_HINTS))
        if not has_hint:
            return True
    if any(phrase in review for phrase in _REVIEW_ABSTRACT_PHRASES):
        has_concrete_food_hint = any(token in review for token in (_REVIEW_FLAVOR_HINTS + _REVIEW_FEATURE_HINTS + _REVIEW_CONCRETE_FOOD_HINTS))
        if not has_concrete_food_hint:
            return True
    return False


def _review_overlaps_recommendations_too_much(review: str, dishes: str) -> bool:
    review_text = str(review or "").strip()
    dishes_text = str(dishes or "").strip()
    if not review_text or not dishes_text:
        return False
    dish_parts = [part.strip() for part in re.split(r"[、,，/\n]+", dishes_text) if part.strip()]
    if len(dish_parts) < 3:
        return False
    hit_count = sum(1 for part in dish_parts if part and part in review_text)
    has_judgement = any(token in review_text for token in ("適合", "口味", "主打", "湯底", "特色", "記憶點", "優惠"))
    return hit_count >= min(4, len(dish_parts)) and not has_judgement


def _review_lacks_concrete_food_detail(review: str, dishes: str) -> bool:
    review_text = str(review or "").strip()
    dishes_text = str(dishes or "").strip()
    if not review_text:
        return True
    has_abstract_phrase = any(token in review_text for token in _REVIEW_ABSTRACT_PHRASES)
    if not has_abstract_phrase:
        return False
    dish_parts = [part.strip() for part in re.split(r"[、,，/\n]+", dishes_text) if part.strip()]
    generic_dish_terms = {"早午餐", "咖啡", "飲料", "甜點", "主餐", "套餐"}
    concrete_dish_parts = [part for part in dish_parts if part not in generic_dish_terms]
    has_concrete_dish_reference = any(part in review_text for part in concrete_dish_parts)
    has_strong_food_detail = any(token in review_text for token in ("湯底", "口感", "脆彈", "入口即化", "酸香", "鹹香", "鮮甜", "炙燒"))
    return (not has_concrete_dish_reference) and (not has_strong_food_detail)


def _build_location_id(shop_name, address, gmap_link=""):
    base = "|".join(
        [
            str(shop_name or "").strip().lower(),
            str(address or "").strip().lower(),
            str(gmap_link or "").strip().lower(),
        ]
    )
    return hashlib.md5(base.encode("utf-8")).hexdigest()


def _extract_booking_url(reservation_info):
    _phone, website = _extract_contact_parts(reservation_info)
    if website and re.match(r"^https?://", website, flags=re.IGNORECASE):
        return website
    return ""


def _build_food_journal_url(item: dict, notebook_id: str = "") -> str:
    lat = str(item.get("latitude") or item.get("地圖經度") or "").strip()
    lng = str(item.get("longtitude") or item.get("longitude") or item.get("地圖緯度") or "").strip()
    if _is_unknown_value(lat) or _is_unknown_value(lng):
        return ""
    url = web_url(f"/u/redirect?lat={lat}&lng={lng}")
    notebook = str(notebook_id or "").strip()
    if notebook:
        url += f"&notebook_id={notebook}"
    return url


def _build_restaurant_detail_url(
    line_user_id: str,
    location_id: str,
    notebook_id: str = "",
    chat_context: str = "",
    chat_group_id: str = "",
) -> str:
    line_user = str(line_user_id or "").strip()
    location = str(location_id or "").strip()
    if not line_user or not location:
        return ""

    path = web_url(f"/u/{quote(line_user, safe='')}/restaurants/{quote(location, safe='')}")
    query = {}
    if notebook_id:
        query["notebook_id"] = str(notebook_id).strip()
    if chat_context:
        query["chat_context"] = str(chat_context).strip()
    if chat_group_id:
        query["chat_group_id"] = str(chat_group_id).strip()
    return f"{path}?{urlencode(query)}" if query else path


def _build_poll_webapp_url(notebook: dict, entry: str = "") -> str:
    notebook_id = str(notebook.get("notebook_id") or "").strip()
    group_id = str(notebook.get("owner_group_id") or "").strip()
    next_path = "/u/polls"
    query = {}
    if notebook_id:
        query["notebook_id"] = notebook_id
    if group_id:
        query["group_id"] = group_id
    if str(entry or "").strip():
        query["entry"] = str(entry).strip()
    if query:
        next_path = f"{next_path}?{urlencode(query)}"
    return web_url(f"/u/redirect?next={quote(next_path, safe='/?=&:_-')}")


def _merge_conclusion_with_google(data, google_meta, *, allow_ai=True):
    ig_comment = str(data.get("評語", "不知道")).strip()
    dishes = str(data.get("推薦餐點", "不知道")).strip()
    rating = google_meta.get("rating", "不知道")
    good_review = google_meta.get("good_review", "不知道")
    bad_review = google_meta.get("bad_review", "不知道")
    super_bad_review = google_meta.get("super_bad_review", "不知道")
    super_bad_reason = google_meta.get("super_bad_reason", "")
    super_bad_category = google_meta.get("super_bad_category", "none")
    super_bad_score = google_meta.get("super_bad_score", 0)
    super_bad_count = google_meta.get("super_bad_count", 0)
    review_suspicion_score = google_meta.get("review_suspicion_score", google_meta.get("google_review_suspicion_score", 0))
    review_suspicion_level = google_meta.get("review_suspicion_level", google_meta.get("google_review_suspicion_level", ""))
    review_suspicion_reasons = google_meta.get("review_suspicion_reasons", google_meta.get("google_review_suspicion_reasons", []))
    gemini_summary = str(google_meta.get("google_gemini_summary") or "").strip()
    gemini_summary_source = str(google_meta.get("google_gemini_summary_source") or "").strip()
    gemini_disclosure = str(google_meta.get("google_gemini_disclosure") or "").strip()
    original_review = _normalize_original_review(ig_comment, REVIEW_MAX_LEN)
    data["你的評價"] = original_review or "不知道"
    data["Google星等"] = rating if rating is not None else "不知道"

    data["Google評價"] = gemini_summary
    data["google_gemini_summary"] = gemini_summary
    data["google_gemini_summary_source"] = gemini_summary_source
    data["google_gemini_disclosure"] = gemini_disclosure
    data["google_good_review"] = str(good_review or "").strip() if not _is_unknown_value(good_review) else ""
    data["google_bad_review"] = str(bad_review or "").strip() if not _is_unknown_value(bad_review) else ""
    data["google_super_bad_review"] = str(super_bad_review or "").strip() if not _is_unknown_value(super_bad_review) else ""
    data["google_super_bad_reason"] = str(super_bad_reason or "").strip()
    data["google_super_bad_category"] = str(super_bad_category or "none").strip()
    data["google_super_bad_score"] = super_bad_score
    data["google_super_bad_count"] = super_bad_count
    data["google_review_suspicion_score"] = _safe_int(review_suspicion_score)
    data["google_review_suspicion_level"] = str(review_suspicion_level or "").strip()
    data["google_review_suspicion_reasons"] = review_suspicion_reasons if isinstance(review_suspicion_reasons, list) else []
    data["google_rating_count"] = google_meta.get("userRatingCount") or google_meta.get("rating_count") or data.get("google_rating_count")
    detail_json = data.get("detail_json") if isinstance(data.get("detail_json"), dict) else {}
    data["detail_json"] = {
        **detail_json,
        "google_gemini_summary": gemini_summary,
        "google_gemini_summary_source": gemini_summary_source,
        "google_gemini_disclosure": gemini_disclosure,
    }

    merged = ""
    if (
        original_review
        and original_review != "Google Maps 店家資訊整理"
        and not _review_needs_tanchigou_rewrite(original_review)
        and not _review_overlaps_recommendations_too_much(original_review, dishes)
        and not _review_lacks_concrete_food_detail(original_review, dishes)
    ):
        merged = original_review
    if not merged and allow_ai:
        try:
            ai_manager = HugginManager()
            ai_text = ai_manager.rewrite_critic_review(
                ig_comment=ig_comment,
                rating=rating,
                good_review=good_review,
                bad_review=bad_review,
                limit=REVIEW_MAX_LEN,
            )
            if (
                ai_text
                and len(ai_text) <= REVIEW_MAX_LEN
                and not _review_needs_tanchigou_rewrite(ai_text)
                and not _review_overlaps_recommendations_too_much(ai_text, dishes)
                and not _review_lacks_concrete_food_detail(ai_text, dishes)
            ):
                merged = ai_text
        except Exception as err:
            print(f"rewrite critic review failed: {err}")

    if not merged:
        merged = _fit_review_sentence_no_truncate(
            ig_comment=ig_comment,
            rating=rating,
            good_review=good_review,
            bad_review=bad_review,
            limit=REVIEW_MAX_LEN,
        )

    data["評語"] = merged
    data["conclusion"] = merged
    return merged


def _safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _super_bad_warning_thresholds():
    return (
        _safe_int(os.getenv("HOJA_SUPER_BAD_WARNING_SCORE", "7"), 7),
        _safe_int(os.getenv("HOJA_SUPER_BAD_WARNING_MIN_COUNT", "1"), 1),
    )


def _super_bad_payload_parts(payload):
    bad_review = str(
        payload.get("google_bad_review")
        or payload.get("bad_review")
        or ""
    ).strip()
    review = str(
        payload.get("google_super_bad_review")
        or payload.get("super_bad_review")
        or bad_review
        or ""
    ).strip()
    reason = str(
        payload.get("google_super_bad_reason")
        or payload.get("super_bad_reason")
        or ""
    ).strip()
    category = str(
        payload.get("google_super_bad_category")
        or payload.get("super_bad_category")
        or "other"
    ).strip()
    score = _safe_int(payload.get("google_super_bad_score", payload.get("super_bad_score", 0)))
    count = _safe_int(payload.get("google_super_bad_count", payload.get("super_bad_count", 0)))
    return review, reason, category, score, count


def _should_show_super_bad_warning(payload):
    if not isinstance(payload, dict):
        return False
    review, _reason, _category, score, count = _super_bad_payload_parts(payload)
    if not _is_unknown_value(review):
        return True
    rating = _payload_google_rating(payload)
    return rating > 0 and rating <= _low_rating_warning_threshold()


_GENERIC_FIVE_STAR_PHRASES = (
    "餐點美味",
    "服務親切",
    "值得推薦",
    "環境舒適",
    "服務很好",
    "食物好吃",
    "下次再來",
    "推薦大家",
    "值得再訪",
    "非常棒",
    "用餐體驗",
    "再次光臨",
    "店家用心",
    "品質優良",
)
_CONSUMPTION_DETAIL_TERMS = (
    "牛舌", "燉飯", "牛肉", "雞肉", "豬肉", "海鮮", "火鍋", "咖啡", "拉麵", "牛肉麵",
    "價格", "元", "$", "份量", "排隊", "候位", "分鐘", "小時", "座位", "靠窗", "二樓",
    "樓梯", "嬰兒車", "偏甜", "偏鹹", "偏辣", "口味", "烤網", "冷氣", "油煙", "菜單",
)


def _safe_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _payload_google_rating(payload):
    return _safe_float(
        payload.get("Google星等", payload.get("google_rating", payload.get("rating", 0))),
        0.0,
    )


def _low_rating_warning_threshold():
    return _safe_float(os.getenv("HOJA_BAD_REVIEW_WARNING_RATING", "3.0"), 3.0)


def _parse_review_date(value):
    text = str(value or "").strip()
    if not text:
        return None
    normalized = text.replace("/", "-")
    match = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", normalized)
    if match:
        try:
            return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3))).date()
        except ValueError:
            return None
    try:
        return datetime.fromisoformat(normalized.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _review_has_consumption_detail(text):
    review = str(text or "")
    if any(term in review for term in _CONSUMPTION_DETAIL_TERMS):
        return True
    return bool(re.search(r"\d+\s*(分鐘|小時|元|人|點|次)", review))


def _is_generic_positive_review(text):
    review = str(text or "").strip()
    if not review:
        return False
    phrase_hits = sum(1 for phrase in _GENERIC_FIVE_STAR_PHRASES if phrase in review)
    return phrase_hits >= 2 and not _review_has_consumption_detail(review)


def _review_similarity_key(text):
    review = re.sub(r"[，。！？、,.!?\s]+", "", str(text or "").lower())
    for token in _CONSUMPTION_DETAIL_TERMS:
        review = review.replace(token.lower(), "")
    return review[:24]


def _review_suspicion_level(score):
    if score <= 2:
        return "沒有明顯異常"
    if score <= 4:
        return "輕度疑慮"
    if score <= 6:
        return "值得深入查"
    return "高度異常，但不直接斷言造假"


def _calculate_review_suspicion(reviews):
    rows = [row for row in (reviews or []) if isinstance(row, dict)]
    five_star_rows = [row for row in rows if _safe_float(row.get("rating")) >= 4.5]
    score = 0
    reasons = []

    by_day = {}
    for row in five_star_rows:
        day = _parse_review_date(row.get("time") or row.get("date") or row.get("created_at"))
        if day:
            by_day[day] = by_day.get(day, 0) + 1
    if by_day:
        max_daily = max(by_day.values())
        window_max = 0
        for day in by_day:
            window_total = sum(by_day.get(day + timedelta(days=offset), 0) for offset in range(3))
            window_max = max(window_max, window_total)
        if max_daily >= 15 or window_max >= 30:
            score += 2
            reasons.append("短時間出現大量五星評論")

    if len(five_star_rows) >= 5:
        generic_count = sum(1 for row in five_star_rows if _is_generic_positive_review(row.get("text", "")))
        if generic_count / len(five_star_rows) >= 0.6:
            score += 1
            reasons.append("大量五星內容偏空泛")

        no_detail_count = sum(1 for row in five_star_rows if not _review_has_consumption_detail(row.get("text", "")))
        if no_detail_count / len(five_star_rows) >= 0.7:
            score += 1
            reasons.append("大量五星缺少菜名、價格、排隊時間等消費細節")

        similarity_counts = {}
        for row in five_star_rows:
            key = _review_similarity_key(row.get("text", ""))
            if key:
                similarity_counts[key] = similarity_counts.get(key, 0) + 1
        if similarity_counts and max(similarity_counts.values()) >= 3:
            score += 1
            reasons.append("多則五星句型或用詞高度雷同")

    detail_rows = [row for row in rows if _review_has_consumption_detail(row.get("text", ""))]
    if len(rows) >= 5 and len(detail_rows) / len(rows) >= 0.5:
        score -= 1
        reasons.append("評論包含較多具體菜色或消費經驗，疑慮下修")

    score = max(0, min(10, score))
    return {"score": score, "level": _review_suspicion_level(score), "reasons": reasons}


def _review_rows_from_payload(payload):
    for key in ("google_review_rows", "review_rows", "reviews", "rows"):
        value = payload.get(key)
        if isinstance(value, list):
            return value
    return []


def _review_suspicion_from_payload(payload):
    explicit_score = payload.get("google_review_suspicion_score", payload.get("review_suspicion_score"))
    if explicit_score not in (None, ""):
        score = max(0, min(10, _safe_int(explicit_score)))
        reasons = payload.get("google_review_suspicion_reasons", payload.get("review_suspicion_reasons", []))
        if not isinstance(reasons, list):
            reasons = [str(reasons)]
        return {"score": score, "level": _review_suspicion_level(score), "reasons": [str(reason) for reason in reasons if str(reason).strip()]}
    rows = _review_rows_from_payload(payload)
    if rows:
        return _calculate_review_suspicion(rows)
    return {"score": 0, "level": _review_suspicion_level(0), "reasons": []}


_BAD_REVIEW_HIGHLIGHT_TERMS = (
    "食物中毒",
    "補餐非常慢",
    "完全沒有層次",
    "評論不實",
    "只剩下鹹味",
    "極度失望",
    "超級失望",
    "不會回訪",
    "沒有香氣",
    "態度不好",
    "服務不好",
    "服務很慢",
    "沒有層次",
    "不值這個價",
    "價格不符",
    "價位不符",
    "排隊太久",
    "份量太少",
    "餐具不乾淨",
    "不新鮮",
    "拉肚子",
    "不好吃",
    "不推薦",
    "等很久",
    "候位久",
    "上菜慢",
    "補餐慢",
    "衛生差",
    "環境髒",
    "冷氣壞",
    "太貴",
    "太鹹",
    "死鹹",
    "異味",
    "蟑螂",
    "蒼蠅",
    "雜物",
)


def _bad_review_excerpts(review, limit=4):
    normalized = str(review or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []

    excerpts = []
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n+", normalized) if part.strip()]
    for paragraph in paragraphs:
        sentences = [
            sentence.strip()
            for sentence in re.split(r"(?<=[。！？!?])\s*", paragraph)
            if sentence.strip()
        ]
        excerpts.extend(sentences or [paragraph])
        if len(excerpts) >= limit:
            break
    return excerpts[:limit]


def _bad_review_highlight_spans(text):
    terms = sorted(_BAD_REVIEW_HIGHLIGHT_TERMS, key=len, reverse=True)
    pattern = re.compile(
        "(" + "|".join(re.escape(term) for term in terms) + r"|\d+(?:\.\d+)?/5)"
    )
    spans = []
    for part in pattern.split(str(text or "")):
        if not part:
            continue
        span = {"type": "span", "text": part}
        if pattern.fullmatch(part):
            span["weight"] = "bold"
        spans.append(span)
    return spans


def _bad_review_excerpt_box(text):
    return {
        "type": "box",
        "layout": "horizontal",
        "contents": [
            {
                "type": "text",
                "text": "📣",
                "size": "sm",
                "flex": 0,
                "color": "#9E3F34",
            },
            {
                "type": "text",
                "contents": _bad_review_highlight_spans(text),
                "size": "sm",
                "wrap": True,
                "flex": 1,
                "margin": "sm",
                "color": FLEX_COLOR_TEXT,
            },
        ],
        "borderWidth": "1px",
        "borderColor": FLEX_COLOR_LINE,
        "cornerRadius": "4px",
        "paddingAll": "10px",
        "margin": "sm",
    }


def _build_super_bad_reply(payload):
    if not _should_show_super_bad_warning(payload):
        return None
    review, _reason, _category, _score, _count = _super_bad_payload_parts(payload)
    has_review_text = not _is_unknown_value(review)
    rating = _payload_google_rating(payload)
    title = "差評警告" if has_review_text else "評價警告"
    shop_name = str(
        payload.get("shop_name")
        or payload.get("店家名稱")
        or payload.get("Google店家名稱")
        or "這家店"
    ).strip()
    shop_line = shop_name
    if rating > 0:
        shop_line = f"{shop_name} · Google {rating:g}"
    excerpts = _bad_review_excerpts(review) if has_review_text else []
    if not excerpts:
        excerpts = ["Google 星等偏低，建議先查看近期評論。"]

    body_contents = [
        {
            "type": "text",
            "text": "貪吃狗雷店偵測",
            "size": "xs",
            "weight": "bold",
            "color": "#9E3F34",
        },
        {
            "type": "text",
            "text": title,
            "size": "xl",
            "weight": "bold",
            "color": FLEX_COLOR_TEXT,
            "margin": "sm",
        },
        {
            "type": "text",
            "text": shop_line,
            "size": "sm",
            "color": FLEX_COLOR_SUBTEXT,
            "wrap": True,
            "margin": "sm",
        },
        {"type": "separator", "margin": "lg", "color": FLEX_COLOR_LINE},
        {
            "type": "text",
            "text": "貪吃狗幫你檢查了一下評價，發現....",
            "size": "sm",
            "color": FLEX_COLOR_SUBTEXT,
            "wrap": True,
            "margin": "lg",
        },
        {
            "type": "text",
            "text": "重點差評" if has_review_text else "評價重點",
            "size": "sm",
            "weight": "bold",
            "color": FLEX_COLOR_TEXT,
            "wrap": True,
            "margin": "md",
        },
    ]
    body_contents.extend(_bad_review_excerpt_box(excerpt) for excerpt in excerpts)
    suspicion = _review_suspicion_from_payload(payload)
    if suspicion["score"] >= 3:
        body_contents.append(
            {
                "type": "text",
                "text": f"洗評疑慮 {suspicion['score']}/10 · {suspicion['level']}",
                "size": "xs",
                "color": "#9E3F34",
                "wrap": True,
                "margin": "md",
            }
        )
        body_contents.append(
            {
                "type": "text",
                "text": "評論異常不等於造假。",
                "size": "xs",
                "color": FLEX_COLOR_SUBTEXT,
                "wrap": True,
                "margin": "sm",
            }
        )
    body_contents.append(
        {
            "type": "text",
            "text": "出現警告不代表餐廳不好，但建議您參考一下評價再動",
            "size": "xs",
            "color": FLEX_COLOR_SUBTEXT,
            "wrap": True,
            "margin": "lg",
        }
    )

    contents = {
        "type": "bubble",
        "styles": {"body": {"backgroundColor": FLEX_COLOR_BG}},
        "body": {
            "type": "box",
            "layout": "vertical",
            "contents": body_contents,
            "paddingAll": "18px",
        },
    }
    map_link = str(
        payload.get("gmap_link")
        or payload.get("super_bad_target")
        or payload.get("貼文連結")
        or ""
    ).strip()
    parsed_map_link = urlparse(map_link)
    if parsed_map_link.scheme in {"http", "https"} and parsed_map_link.netloc:
        contents["styles"]["footer"] = {"backgroundColor": FLEX_COLOR_BG}
        contents["footer"] = {
            "type": "box",
            "layout": "vertical",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": FLEX_COLOR_PRIMARY,
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "查看 Google 最新評論",
                        "uri": map_link,
                    },
                }
            ],
            "paddingAll": "14px",
        }
    return FlexSendMessage(
        alt_text=f"{title}：{shop_name}",
        contents=contents,
    )


def _attach_google_opening_hours(data, google_meta):
    if not isinstance(data, dict):
        return data
    if not isinstance(google_meta, dict):
        google_meta = {}

    opening_hours_text = google_meta.get("opening_hours_text", "不知道")
    opening_hours_raw = google_meta.get("opening_hours_raw")
    opening_hours_structured = google_meta.get("opening_hours_structured")

    data["營業時間"] = opening_hours_text if opening_hours_text else "不知道"
    data["opening_hours_text"] = data["營業時間"]
    data["營業時間原始資料"] = opening_hours_raw
    data["opening_hours_raw"] = opening_hours_raw
    data["營業時間結構化資料"] = opening_hours_structured
    data["opening_hours_structured"] = opening_hours_structured
    return data


def _attach_detail_fields(data, google_meta):
    if not isinstance(data, dict):
        return data
    if not isinstance(google_meta, dict):
        google_meta = {}

    primary_type = str(google_meta.get("primary_type") or "").strip()
    provider_types = [
        str(value).strip()
        for value in (google_meta.get("types") or [])
        if str(value).strip()
    ]
    if primary_type:
        data["primary_type"] = primary_type
    if provider_types:
        data["types"] = provider_types
    provider_place_id = str(
        google_meta.get("_selected_place_id") or google_meta.get("place_id") or ""
    ).strip()
    if provider_place_id:
        data["google_place_id"] = provider_place_id

    reservation_info = data.get("預約方式", google_meta.get("reservation_info", ""))
    booking_url = _extract_booking_url(reservation_info)
    if booking_url:
        data["訂位網站"] = booking_url
        data["booking_url"] = booking_url

    promo_summary = str(data.get("promo_summary") or data.get("優惠活動") or "").strip()
    if promo_summary:
        data["優惠活動"] = promo_summary
        data["promo_summary"] = promo_summary

    gmap_link = data.get("gmap_link", google_meta.get("gmap_link", ""))
    data["location_id"] = data.get("location_id") or _build_location_id(
        data.get("店家名稱", ""),
        data.get("店家地址", ""),
        gmap_link,
    )
    data["source_trace"] = data.get("source_trace") or {
        "google": {
            "has_rating": not _is_unknown_value(data.get("Google星等")),
            "has_hours": not _is_unknown_value(data.get("營業時間")),
            "has_booking": bool(data.get("booking_url")),
        },
        "post": {
            "has_user_review": not _is_unknown_value(data.get("你的評價")),
            "has_recommended_dishes": not _is_unknown_value(data.get("推薦餐點")),
            "has_promo_summary": bool(data.get("promo_summary")),
        },
    }
    match_status = str(google_meta.get("_google_match_status") or "").strip()
    if match_status:
        data["google_match_status"] = match_status
        detail_json = data.get("detail_json") if isinstance(data.get("detail_json"), dict) else {}
        data["detail_json"] = {
            **detail_json,
            "google_match": {
                "status": match_status,
                "source": google_meta.get("_match_source"),
                "confidence": google_meta.get("_match_confidence"),
                "scores": google_meta.get("_match_scores") or [],
                "reason_codes": google_meta.get("_match_reason_codes") or [],
                "selected_place_id": google_meta.get("_selected_place_id"),
                "arbitration": google_meta.get("_arbitration") or {},
            },
        }
    return data

def _host_matches_domain(host, domain):
    return host == domain or host.endswith("." + domain)

def _host_matches_brand(host, brand):
    return host == brand or host.startswith(brand + ".") or f".{brand}." in host


def _website_button_label(website_url):
    raw = str(website_url or "").strip()
    if not raw:
        return "打開官網"

    parse_target = raw if "://" in raw else f"https://{raw}"
    try:
        parsed = urlparse(parse_target)
    except Exception:
        return "打開官網"

    host = (parsed.netloc or "").lower()
    if "@" in host:
        host = host.split("@", 1)[-1]
    host = host.split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]

    if _host_matches_domain(host, "facebook.com") or host in {"fb.me", "fb.com"}:
        return "打開FB"
    if _host_matches_domain(host, "instagram.com") or host == "ig.me":
        return "打開IG"

    if _host_matches_brand(host, "ubereats"):
        return "打開Uber Eats"
    if _host_matches_brand(host, "foodpanda"):
        return "打開foodpanda"
    if _host_matches_domain(host, "grab.com"):
        return "打開Grab"
    if _host_matches_brand(host, "deliveroo"):
        return "打開Deliveroo"
    if _host_matches_brand(host, "doordash"):
        return "打開DoorDash"

    reservation_sites = [
        ("inline.app", "inline"),
        ("eztable.com", "EZTABLE"),
        ("funnow.com", "FunNow"),
        ("opentable.com", "OpenTable"),
        ("resy.com", "Resy"),
        ("sevenrooms.com", "SevenRooms"),
        ("chope.co", "Chope"),
        ("tablecheck.com", "TableCheck"),
        ("tabelog.com", "Tabelog"),
        ("gurunavi.co.jp", "ぐるなび"),
        ("hotpepper.jp", "ホットペッパー"),
        ("ozmall.co.jp", "OZmall"),
        ("epark.jp", "EPARK"),
        ("catchtable.co.kr", "CatchTable"),
        ("dianping.com", "大眾點評"),
        ("meituan.com", "美團"),
        ("klook.com", "Klook"),
        ("kkday.com", "KKday"),
        ("trip.com", "Trip.com"),
    ]
    for domain, name in reservation_sites:
        if _host_matches_domain(host, domain):
            return f"打開{name}"

    if _host_matches_brand(host, "opentable"):
        return "打開OpenTable"
    if _host_matches_brand(host, "trip"):
        return "打開Trip.com"

    return "打開官網"


AI_LABEL_FALLBACK = "這家店，無法被貪吃狗定義"


def _normalize_ai_labels(labels, max_count=5):
    if isinstance(labels, str):
        labels = re.split(r"[|｜、,，\n]+", labels)
    if not isinstance(labels, (list, tuple)):
        labels = []

    normalized = []
    seen = set()
    for raw in labels:
        label = re.sub(r"^[-•·\s]+", "", str(raw or "")).strip()
        if not label or len(label) > 24:
            continue
        key = re.sub(r"[^\w\u4e00-\u9fff]+", "", label, flags=re.UNICODE).lower()
        if not key or key in seen:
            continue
        seen.add(key)
        normalized.append(label)
        if len(normalized) >= max(1, int(max_count)):
            break
    return normalized or [AI_LABEL_FALLBACK]


def _format_google_rating_line(rating, rating_count=None):
    try:
        rating_value = float(str(rating).strip())
    except (TypeError, ValueError):
        return "Google 星等未提供"
    star_count = max(1, min(5, int(rating_value + 0.5)))
    rating_text = f"{rating_value:.1f} {'⭐' * star_count}"
    try:
        count_value = int(str(rating_count).replace(",", "").strip())
    except (TypeError, ValueError):
        count_value = 0
    if count_value > 0:
        rating_text += f" ({count_value:,})"
    return rating_text


def _dish_emoji(dish):
    text = str(dish or "")
    emoji_rules = [
        (("辣", "麻辣", "香辣"), "🌶️"),
        (("牛", "豬", "肉", "排骨", "牛排", "燒肉"), "🥩"),
        (("雞", "雞排"), "🍗"),
        (("魚", "蝦", "蟹", "海鮮"), "🐟"),
        (("麵", "拉麵", "麵線"), "🍜"),
        (("飯", "丼", "咖哩"), "🍚"),
        (("甜點", "蛋糕", "布丁"), "🍰"),
        (("咖啡",), "☕"),
        (("飲料", "茶", "果汁"), "🥤"),
    ]
    for keywords, emoji in emoji_rules:
        if any(keyword in text for keyword in keywords):
            return emoji
    return "🍽️"


def _format_recommended_dishes(value):
    raw = str(value or "").strip()
    if not raw or _is_unknown_value(raw):
        return "- 尚未提供推薦餐點"
    dishes = [part.strip() for part in re.split(r"[、,，/｜|\n]+", raw) if part.strip()]
    return "- " + "｜".join(f"{_dish_emoji(dish)} {dish}" for dish in dishes)


def _format_gemini_summary(value):
    raw = str(value or "").strip()
    if not raw or _is_unknown_value(raw):
        return ""
    sentences = [part.strip() for part in re.split(r"(?<=[。！？!?])\s*|\n+", raw) if part.strip()]
    return "\n".join("- " + re.sub(r"^[-•*]\s*", "", sentence) for sentence in sentences)


def _build_restaurant_copy_text(data):
    data = data if isinstance(data, dict) else {}
    post_name = str(data.get("店家名稱") or data.get("shop_name") or "不知道").strip()
    google_name = str(data.get("Google店家名稱") or data.get("店家名稱") or post_name).strip()
    name_line = post_name if google_name == post_name or _is_unknown_value(google_name) else f"{post_name}（{google_name}）"
    address = str(data.get("店家地址") or data.get("google_address") or "不知道").strip()
    post_summary = str(data.get("評語") or data.get("conclusion") or "不知道").strip()
    rating = data.get("Google星等") or data.get("google_rating") or data.get("rating")
    rating_count = data.get("google_rating_count") or data.get("rating_count") or data.get("userRatingCount")
    gemini_summary = _format_gemini_summary(data.get("google_gemini_summary") or data.get("Google評價"))

    sections = [
        f"🍽️ {name_line}\n📍 {address}",
        _format_google_rating_line(rating, rating_count),
        f"📝 貼文總結\n{post_summary}",
        f"👑 推薦餐點\n{_format_recommended_dishes(data.get('推薦餐點'))}",
    ]
    if gemini_summary:
        sections.append(f"🤖 AI 總結\n{gemini_summary}")
    if str(data.get("google_match_status") or "") == "llm_rejected_all":
        sections.append("Hoja眼殘～Google地圖沒看到這家耶")
    return "\n\n".join(sections)


FLEX_LABEL_PILL_COLORS = ["#557A54", "#8B5E3C", "#2F6E7A", "#A86A2C", "#7A4E7E"]
# Widths are in half-width units (≈5.5px at size "xs"); a standard bubble body
# leaves about 220px, and each pill costs its text plus padding and row spacing.
FLEX_LABEL_ROW_WIDTH = 40
FLEX_LABEL_PILL_OVERHEAD = 5


def _label_display_width(label):
    width = 0
    for char in str(label or ""):
        width += 1 if ord(char) < 0x2000 else 2
    return width


def _build_label_pill(label, color):
    return {
        "type": "box",
        "layout": "vertical",
        "flex": 0,
        "backgroundColor": color,
        "cornerRadius": "20px",
        "paddingStart": "10px",
        "paddingEnd": "10px",
        "paddingTop": "4px",
        "paddingBottom": "4px",
        "contents": [
            {
                "type": "text",
                "text": str(label),
                "size": "xs",
                "color": "#FFFFFF",
                "wrap": False,
            }
        ],
    }


def _build_label_pill_box(labels):
    """Lay out AI labels as pill tags; Flex has no flex-wrap so rows are packed by width."""
    pills = []
    for index, label in enumerate(labels or []):
        text = str(label or "").strip()
        if text:
            pills.append((text, FLEX_LABEL_PILL_COLORS[index % len(FLEX_LABEL_PILL_COLORS)]))
    if not pills:
        return None

    rows = []
    current = []
    current_width = 0
    for text, color in pills:
        width = _label_display_width(text) + FLEX_LABEL_PILL_OVERHEAD
        if current and current_width + width > FLEX_LABEL_ROW_WIDTH:
            rows.append(current)
            current = []
            current_width = 0
        current.append(_build_label_pill(text, color))
        current_width += width
    if current:
        rows.append(current)

    return {
        "type": "box",
        "layout": "vertical",
        "spacing": "sm",
        "contents": [
            {"type": "box", "layout": "horizontal", "spacing": "sm", "contents": row}
            for row in rows
        ],
    }


def _build_google_map_flex(link, shop_name, phone="", website="", food_journal_url="", labels=None, notebook_name="", report_data="", place_data=None):
    contents = []
    map_uri = normalize_web_uri(link)
    journal_uri = normalize_web_uri(food_journal_url)
    phone_uri = normalize_phone_uri(phone)
    website_uri = normalize_web_uri(website)

    # 食記排第一：使用者剛存完一筆，下一步多半是回自己的食記看，而不是開地圖
    if journal_uri:
        contents.append(
            {
                "type": "button",
                "style": "primary",
                "color": FLEX_COLOR_JOURNAL_BUTTON,
                "height": "sm",
                "action": {
                    "type": "uri",
                    "label": _journal_button_label(notebook_name),
                    "uri": journal_uri,
                },
            }
        )

    if map_uri:
        contents.append({
            "type": "button",
            "style": "primary",
            "color": FLEX_COLOR_MAP_BUTTON,
            "height": "sm",
            "action": {"type": "uri", "label": "在 Google 地圖打開", "uri": map_uri},
        })

    if phone_uri:
        contents.append(
            {
                "type": "button",
                "style": "primary",
                "color": FLEX_COLOR_PHONE_BUTTON,
                "height": "sm",
                "action": {"type": "uri", "label": "一鍵撥號", "uri": phone_uri},
            }
        )
    if website_uri:
        contents.append(
            {
                "type": "button",
                "style": "primary",
                "color": FLEX_COLOR_WEBSITE_BUTTON,
                "height": "sm",
                "action": {"type": "uri", "label": _website_button_label(website_uri), "uri": website_uri},
            }
        )

    if map_uri:
        contents.append(_booking_preview_button())
        row = dict(place_data or {}, 店家名稱=shop_name, gmap_link=map_uri)
        if phone or website:
            row["預約方式"] = f"電話: {phone}；官網: {website}"
        share = share_action(shop_name, row, map_uri, _public_place_card(row))
        if share:
            contents.append(_place_flex_button(share, "#31845A"))

    if report_data and contents:
        contents.append(_build_report_button(report_data))

    label_box = _build_label_pill_box(labels)
    if label_box:
        if contents:
            contents = [label_box, {"type": "separator", "margin": "md", "color": FLEX_COLOR_LINE}] + [
                dict(button, margin="md") if index == 0 else button
                for index, button in enumerate(contents)
            ]
        else:
            contents = [label_box]

    if not contents:
        return None

    return FlexSendMessage(
        alt_text="店家地圖與預約資訊",
        contents={
            "type": "bubble",
            "styles": {"body": {"backgroundColor": FLEX_COLOR_BG}},
            "body": {
                "type": "box",
                "layout": "vertical",
                "contents": contents,
            },
        },
    )


def _build_report_button(report_data):
    return {
        "type": "button",
        "style": "primary",
        "color": FLEX_COLOR_REPORT_BUTTON,
        "height": "sm",
        "action": {"type": "postback", "label": "🚩 回報錯誤", "data": report_data, "displayText": "回報錯誤"},
    }


def _extract_contact_parts(reservation_info):
    text = str(reservation_info or "").strip()
    if not text:
        return "", ""
    phone = ""
    website = ""
    m_phone = re.search(r"電話\s*:\s*([^；\n]+)", text)
    if m_phone:
        phone = re.sub(r"\s+", "", m_phone.group(1).strip())
    m_web = re.search(r"(?:官網|網站|訂位網站|Inline|inline)\s*:\s*([^；\n]+)", text)
    if m_web:
        website = m_web.group(1).strip()
    if not website:
        m_url = re.search(r"(https?://[^\s；\n]+)", text, flags=re.IGNORECASE)
        if m_url:
            website = m_url.group(1).strip()
    return phone, website


def _reply_place_data(reply):
    """Read the generic place payload while accepting the rollout-era key."""
    reply = reply if isinstance(reply, dict) else {}
    place_data = reply.get("place_data")
    if not isinstance(place_data, dict):
        place_data = reply.get("restaurant_data")
    return place_data if isinstance(place_data, dict) else reply


def _reply_has_place_data(reply):
    """Return whether a reply uses either supported place payload envelope."""
    if not isinstance(reply, dict):
        return False
    return isinstance(reply.get("place_data"), dict) or isinstance(
        reply.get("restaurant_data"), dict
    )


def build_place_type_confirmation(text, callback_prefix):
    """Ask a user to select the one public type allowed for a saved place."""
    return TextSendMessage(
        text=text,
        quick_reply=QuickReply(
            items=[
                QuickReplyButton(
                    action=PostbackAction(label="餐廳", data=f"{callback_prefix}|type=restaurant")
                ),
                QuickReplyButton(
                    action=PostbackAction(label="景點", data=f"{callback_prefix}|type=attraction")
                ),
                QuickReplyButton(
                    action=PostbackAction(label="飯店", data=f"{callback_prefix}|type=hotel")
                ),
            ]
        ),
    )


def build_place_reply(
    import_result,
    place_data,
    *,
    phone="",
    website="",
    food_journal_url="",
    labels=None,
    notebook_name="",
):
    """Build the shared-import reply without leaking global reuse information."""
    data = place_data if isinstance(place_data, dict) else {}
    messages = []
    card_labels = list(labels or [])
    if import_result is not None and import_result.place_type is not PlaceType.UNKNOWN:
        card_labels = [import_result.place_type.value, *card_labels]
    action_flex = _build_google_map_flex(
        data.get("gmap_link", ""),
        data.get("店家名稱", ""),
        phone=phone,
        website=website,
        food_journal_url=food_journal_url,
        labels=card_labels,
        place_data=data,
        notebook_name=notebook_name,
        report_data=f"tg_report|pid={import_result.place_id}" if import_result is not None else "",
    )
    if action_flex:
        messages.append(action_flex)
    else:
        # Keep a readable fallback when no map or card content can be rendered.
        if import_result is not None and import_result.is_notebook_duplicate:
            messages.append(TextSendMessage(text=DUPLICATE_WARNING))
        messages.append(TextSendMessage(text=_build_restaurant_copy_text(data)))
    return messages


def _confirmed_place_type(selected_type):
    try:
        requested_type = PlaceType(str(selected_type))
    except ValueError:
        raise ValueError("unsupported place type confirmation")
    if requested_type is PlaceType.UNKNOWN:
        raise ValueError("unknown is not a confirmable place type")
    return requested_type


def _confirmation_context_matches(state, callback_context):
    """Bind a postback to the actor and chat that produced its pending state."""
    state = state if isinstance(state, dict) else {}
    callback_context = callback_context if isinstance(callback_context, dict) else {}
    saved = state.get("log_context") if isinstance(state.get("log_context"), dict) else {}
    expected = {
        "user_id": str(state.get("user_id") or "").strip(),
        "actor_line_user_id": str(saved.get("actor_line_user_id") or "").strip(),
        "chat_type": str(saved.get("chat_type") or "").strip(),
        "chat_group_id": str(saved.get("chat_group_id") or "").strip(),
    }
    actual = {key: str(callback_context.get(key) or "").strip() for key in expected}
    return all(not expected[key] or expected[key] == actual[key] for key in expected)


def apply_place_type_confirmation(session_id, state, selected_type, *, session_claimed=False, preview_locked=False):
    """Keep the preview locked through type-choice import and saved-state update."""
    parent_sid = str((state or {}).get("preview_session_id") or "")
    if parent_sid:
        with (nullcontext() if preview_locked else _place_save_lock(parent_sid)):
            parent, error = _load_place_carousel_state(parent_sid, state.get("user_id"))
            if not parent:
                raise KeyError(error)
            index = str(state.get("preview_index", 0))
            if index in (parent.get("saved") or {}):
                return [TextSendMessage("這個地點已經收藏過囉！")]
            if (parent.get("pending_type_sessions") or {}).get(index) != session_id:
                raise KeyError("type confirmation replaced by a newer request")
            return _apply_place_type_confirmation(session_id, state, selected_type,
                                                  session_claimed=session_claimed, parent=parent)
    return _apply_place_type_confirmation(session_id, state, selected_type, session_claimed=session_claimed)


def _apply_place_type_confirmation(session_id, state, selected_type, *, session_claimed=False, parent=None):
    requested_type = _confirmed_place_type(selected_type)

    state = state if isinstance(state, dict) else {}
    row = state.get("row") if isinstance(state.get("row"), dict) else {}
    target_user = str(state.get("user_id") or "").strip()
    if not target_user or not row:
        raise ValueError("type confirmation is missing its pending place")
    result = handle_database_operations(
        target_user,
        row,
        state.get("log_context") or {},
        str(state.get("platform") or "type_confirmation"),
        str(state.get("source_url") or row.get("貼文連結") or row.get("gmap_link") or ""),
        requested_type=requested_type,
        source_place_key=str(state.get("source_place_key") or ""),
    )
    if parent is not None:
        parent_sid = str(state["preview_session_id"])
        index = str(state.get("preview_index", 0))
        parent.setdefault("saved", {})[index] = str(getattr(result, "place_id", "") or "")
        parent.setdefault("pending_type_sessions", {}).pop(index, None)
        _save_multi_select_state(parent_sid, parent)
        MULTI_SELECT_STATE[parent_sid] = parent
    if not session_claimed:
        _delete_pending_text_state(session_id)
        PENDING_TEXT_STATE.pop(session_id, None)
    if parent:
        notebook_label = parent.get("notebook_name") or "食記"
        return [TextSendMessage(f"🦴 已收藏到［{notebook_label}］：{row.get('店家名稱') or '地點'}"),
                _build_place_carousel_flex(parent)]
    return build_place_reply(
        result,
        row,
        phone=_extract_contact_parts(row.get("預約方式", ""))[0],
        website=_extract_contact_parts(row.get("預約方式", ""))[1],
    )


def consume_place_type_confirmation(session_id, selected_type, callback_context):
    """Validate then atomically claim a callback before exactly one import."""
    _confirmed_place_type(selected_type)
    _cleanup_expired_place_type_confirmation_memory()
    pending = _get_pending_text_state(session_id) or {}
    parent_sid = str(pending.get("preview_session_id") or "")
    with (_place_save_lock(parent_sid) if parent_sid else nullcontext()):
        state = _claim_place_type_confirmation_state(session_id, callback_context)
        PENDING_TEXT_STATE.pop(session_id, None)
        if not state:
            raise KeyError("type confirmation is expired or already used")
        if not _confirmation_context_matches(state, callback_context):
            raise PermissionError("type confirmation belongs to another LINE context")
        return apply_place_type_confirmation(
            session_id, state, selected_type, session_claimed=True, preview_locked=bool(parent_sid)
        )


def _build_restaurant_success_message(reply, food_journal_url="", line_user_id="", notebook_name=""):
    reply = reply if isinstance(reply, dict) else {}
    restaurant_data = _reply_place_data(reply)
    # Link-level fields predate the generic payload envelope.  Keep them with
    # the card data at the boundary so both payload shapes render identically.
    if reply.get("gmap_link") and not restaurant_data.get("gmap_link"):
        restaurant_data = dict(restaurant_data)
        restaurant_data["gmap_link"] = reply.get("gmap_link")
    phone, website = _extract_contact_parts(reply.get("reservation_info", ""))
    label_provider_failed = False
    if "ai_labels" not in restaurant_data:
        try:
            restaurant_data["ai_labels"] = _normalize_ai_labels(
                HugginManager().generate_restaurant_labels(
                    restaurant_data,
                    line_user_id=line_user_id,
                )
            )
        except Exception as err:
            print(f"attach restaurant labels failed: {err}")
            restaurant_data["ai_labels"] = [AI_LABEL_FALLBACK]
            label_provider_failed = True
    labels = _normalize_ai_labels(restaurant_data.get("ai_labels", []))
    # A fallback is explanatory text, not a useful card tag.  It must neither
    # create an otherwise empty Flex bubble nor disappear when label generation
    # itself failed.
    if labels == [AI_LABEL_FALLBACK]:
        labels = []
        if label_provider_failed:
            restaurant_data = dict(restaurant_data)
            restaurant_data["評語"] = (
                f"{restaurant_data.get('評語') or '不知道'}\n{AI_LABEL_FALLBACK}"
            )
    return build_place_reply(
        reply.get("import_result"),
        restaurant_data,
        phone=phone,
        website=website,
        food_journal_url=food_journal_url,
        labels=labels,
        notebook_name=notebook_name,
    )


def _build_contact_flex(phone, website):
    buttons = []
    if phone:
        buttons.append({
            "type": "button",
            "style": "primary",
            "color": FLEX_COLOR_ACCENT,
            "height": "sm",
            "action": {"type": "uri", "label": "一鍵撥號", "uri": f"tel:{phone}"},
        })
    if website:
        buttons.append({
            "type": "button",
            "style": "primary",
            "color": FLEX_COLOR_PRIMARY,
            "height": "sm",
            "action": {"type": "uri", "label": _website_button_label(website), "uri": str(website)},
        })
    if not buttons:
        return None
    return FlexSendMessage(
        alt_text="預約資訊",
        contents={
            "type": "bubble",
            "styles": {"body": {"backgroundColor": FLEX_COLOR_BG}},
            "body": {
                "type": "box",
                "layout": "vertical",
                "contents": [{"type": "text", "text": "預約資訊", "weight": "bold", "size": "md", "color": FLEX_COLOR_TEXT}] + buttons,
            },
        },
    )


def generate_crc32_hash(input_string):
    # CRC32 hash to 16 bits
    print("input_string: "+ input_string )
    return '%08X' % (zlib.crc32(input_string.encode()) & 0xFFFFFFFF)


def _resolve_google_strategy(google_strategy=None):
    strategy = str(google_strategy or os.getenv("GOOGLE_LINK_STRATEGY", "robust")).strip().lower()
    if strategy not in {"robust", "legacy"}:
        return "robust"
    return strategy


def _detailed_failure_message(stage: str, reason: str, suggestion: str = "") -> str:
    parts = [f"失敗階段：{stage}", f"原因：{reason}"]
    if suggestion:
        parts.append(f"建議：{suggestion}")
    return "；".join(parts)


def _handle_ig_story_post(msg, userId, google_strategy=None, quota_line_user_id="", log_context=None):
    crawl_result = PostManager.getIgPost(msg)
    if isinstance(crawl_result, tuple):
        author = crawl_result[0] if len(crawl_result) > 0 else "unknown_user"
        text_to_check = crawl_result[1] if len(crawl_result) > 1 else ""
    else:
        author, text_to_check = "unknown_user", str(crawl_result or "")
    text_norm = str(text_to_check or "").strip().lower()
    if not text_to_check or text_norm in {"unknown", "unknown.", "none"}:
        detailed_message = _detailed_failure_message(
            "抓取 IG 限動內容",
            "抓不到限動文字或地標標籤，通常是 IG 限時內容失效、未登入限制，或貼文本身沒有可讀文字。",
            "可補店名加地址，或直接貼 Google Maps 連結。",
        )
        _log_hoja_event(
            event_type="group_parse_failed_pre_google" if str((log_context or {}).get("chat_type") or "") == "group" else "shared_parse_result",
            status="failed",
            message=detailed_message,
            source_url=msg,
            platform="IG Story",
            context=log_context,
            detail={
                "stage": "crawl",
                "reason_code": "story_text_unavailable",
                "reason": "抓不到 IG 限動文字或地標標籤。",
                "suggestion": "補店名與地址，或改貼 Google Maps 連結。",
            },
        )
        return {
            "text": "我偵測到這是 IG 限動連結，但目前抓不到限動地標標籤（IG 常限制未登入/短時效內容）。\n"
                    "請直接補一行：店名 + 地址，或貼 Google Maps 連結，我會立刻幫你整理寫入食記。",
            "silent_group": str((log_context or {}).get("chat_type") or "") == "group",
        }

    # 有抓到文字時，沿用既有流程，盡量從文字中抽店名/地點
    return _handle_social_post(
        msg,
        userId,
        lambda _: (author, text_to_check),
        "IG Story",
        google_strategy=google_strategy,
        quota_line_user_id=quota_line_user_id,
        log_context=log_context,
    )


def _handle_social_post(msg, userId, crawler_fn, platform_name, google_strategy=None, quota_line_user_id="", original_post_name: str = "", log_context=None, maps_parse_only=False):

    print(f"{platform_name}-1")
    _log_hoja_event(
        event_type="shared_link_received",
        status="received",
        message=f"received {platform_name} link",
        source_url=msg,
        platform=platform_name,
        context=log_context,
    )
    if maps_parse_only and platform_name == "Google Maps":
        meta = GeoManager().get_restaurant_from_google_map_link(msg, attach_super_bad=False, parse_only=True)
        crawl_result = ("google_maps", "來源: Google Maps", {"google_meta": meta})
    else:
        crawl_result = crawler_fn(msg)
    crawl_seed = {}
    if isinstance(crawl_result, tuple):
        author = crawl_result[0] if len(crawl_result) > 0 else "unknown_user"
        text_to_check = crawl_result[1] if len(crawl_result) > 1 else ""
        if len(crawl_result) > 2 and isinstance(crawl_result[2], dict):
            crawl_seed = crawl_result[2]
    else:
        author, text_to_check = "unknown_user", str(crawl_result or "")

    author_norm = str(author or "").strip().lower()
    if author_norm == "facebook_login_required":
        detailed_message = _detailed_failure_message(
            "抓取 Facebook 貼文",
            "Facebook 回了登入牆，系統拿不到貼文正文，所以還沒進到餐廳辨識與 Google Place 查找。",
            "改貼公開 permalink、直接貼貼文內文，或補店名加地址。",
        )
        _log_hoja_event(
            event_type="group_parse_failed_pre_google" if str((log_context or {}).get("chat_type") or "") == "group" else "shared_parse_result",
            status="failed",
            message=detailed_message,
            source_url=msg,
            platform=platform_name,
            context=log_context,
            detail={
                "stage": "crawl",
                "reason_code": "facebook_login_required",
                "reason": "Facebook 登入牆阻擋，無法抓到貼文內容。",
                "suggestion": "改貼公開 permalink、直接貼內文，或補店名與地址。",
            },
        )
        return {
            "text": "我目前讀不到這篇 Facebook 貼文完整內容，Facebook 先擋在登入頁後面了。\n"
                    "你可以改貼公開的群組 permalink、直接補貼文內文，或補一行店名＋地址，我就能繼續整理。",
            "silent_group": str((log_context or {}).get("chat_type") or "") == "group",
        }

    if not text_to_check or text_to_check.strip().lower() in {"unknown", "unknown.", "none"}:
        platform_norm = str(platform_name or "").strip().lower()
        is_ig_profile = platform_norm in {"ig", "instagram"} and bool(PostManager._extract_instagram_profile_username(msg))
        detailed_message = _detailed_failure_message(
            "抓取貼文內容",
            "抓不到 IG 個人檔案的自介內容，所以無法辨識餐廳。" if is_ig_profile else f"成功讀到連結，但抓不到 {platform_name} 的可解析文字內容，所以無法進入餐廳辨識。",
            "確認貼文公開，或直接補貼文內文、店名加地址。",
        )
        _log_hoja_event(
            event_type="group_parse_failed_pre_google" if str((log_context or {}).get("chat_type") or "") == "group" else "shared_parse_result",
            status="failed",
            message=detailed_message,
            source_url=msg,
            platform=platform_name,
            context=log_context,
            detail={
                "stage": "crawl",
                "reason_code": "profile_text_unavailable" if is_ig_profile else "post_text_unavailable",
                "reason": f"抓不到 {platform_name} 貼文正文。",
                "suggestion": "確認貼文公開，或改貼貼文內文、店名與地址。",
            },
        )
        if platform_norm in {"ig", "instagram"}:
            if is_ig_profile:
                return {
                    "text": "我目前讀不到這個 IG 個人檔案的自介。請貼一篇公開貼文，或直接傳店名和地址，我就能幫你整理。",
                    "silent_group": str((log_context or {}).get("chat_type") or "") == "group",
                }
            return {
                "text": "我目前抓不到這篇 IG 貼文內容（IG 可能限制未登入擷取）。\n"
                        "你可以直接貼上貼文內文、餐廳名稱/地址，或傳一張截圖，我會改用文字模式幫你整理並寫入食記。",
                "silent_group": str((log_context or {}).get("chat_type") or "") == "group",
            }
        return {
            "text": f"我目前抓不到這篇{platform_name}貼文內容，請確認貼文是公開的再試一次。",
            "silent_group": str((log_context or {}).get("chat_type") or "") == "group",
        }

    if platform_name == "Google Maps":
        seed_name = str(crawl_seed.get("店家名稱", "")).strip()
        seed_addr = str(crawl_seed.get("店家地址", "")).strip()
        google_meta = crawl_seed.get("google_meta", {}) if isinstance(crawl_seed.get("google_meta"), dict) else {}
        if not maps_parse_only and ((not google_meta) or (
            _is_unknown_value(google_meta.get("rating")) and _is_unknown_value(google_meta.get("google_address"))
        )):
            geo_manager = GeoManager()
            strategy = _resolve_google_strategy(google_strategy)
            google_meta = geo_manager.get_restaurant_from_google_map_link(
                msg,
                strategy=strategy,
                attach_super_bad=False,
            )

        shop_name = seed_name if not _is_unknown_value(seed_name) else str(google_meta.get("shop_name", "")).strip()
        shop_addr = seed_addr if not _is_unknown_value(seed_addr) else str(google_meta.get("google_address", "")).strip()
        if _is_unknown_value(shop_name) or _is_unknown_value(shop_addr):
            detailed_message = _detailed_failure_message(
                "解析 Google Maps 連結",
                "連結有讀到，但回填的店名或地址仍然不完整，無法安全寫入。",
                "換另一個 Google Maps 連結，或手動補店名與地址。",
            )
            _log_hoja_event(
                event_type="shared_parse_result",
                status="failed",
                message=detailed_message,
                source_url=msg,
                platform=platform_name,
                context=log_context,
                detail={
                    "stage": "parse_google_maps_link",
                    "reason_code": "google_map_incomplete",
                    "reason": "Google Maps 連結缺少完整店名或地址。",
                    "suggestion": "換一個可正常顯示店名地址的 Google Maps 連結。",
                },
            )
            return {"text": "我有讀到 Google Maps 連結，但店家名稱或地址不完整，先不寫入資料庫。"}

        gpt_reply_json = {
            "店家名稱": shop_name,
            "原文店家名稱": shop_name,
            "Google店家名稱": shop_name,
            "店家地址": shop_addr,
            "評語": "Google Maps 店家資訊整理",
            "推薦餐點": "不知道",
            "Google星等": google_meta.get("rating", "不知道"),
            "預約方式": google_meta.get("reservation_info", "不知道"),
            "地圖經度": google_meta.get("latitude", "Unknown"),
            "地圖緯度": google_meta.get("longitude", "Unknown"),
            "gmap_link": google_meta.get("gmap_link", msg),
            "貼文連結": msg,
            "貼文作者": "google_maps",
        }
        if maps_parse_only:
            _merge_conclusion_with_google(gpt_reply_json, google_meta, allow_ai=False)
        else:
            _merge_conclusion_with_google(gpt_reply_json, google_meta)
        _attach_google_opening_hours(gpt_reply_json, google_meta)
        _attach_detail_fields(gpt_reply_json, google_meta)

        _log_hoja_event(
            event_type="shared_parse_result",
            status="success",
            message=str(gpt_reply_json.get("店家名稱") or "").strip(),
            source_url=msg,
            platform=platform_name,
            context=log_context,
            detail={
                "shop_name": str(gpt_reply_json.get("店家名稱") or "").strip(),
                "shop_address": str(gpt_reply_json.get("店家地址") or "").strip(),
            },
        )
        user_summary = _build_structured_summary(gpt_reply_json)
        return {
            "text": user_summary,
            "place_data": gpt_reply_json,
            "restaurant_data": gpt_reply_json,
            "gmap_link": gpt_reply_json.get("gmap_link"),
            "shop_name": gpt_reply_json.get("店家名稱", ""),
            "reservation_info": gpt_reply_json.get("預約方式", ""),
            "地圖經度": gpt_reply_json.get("地圖經度", ""),
            "地圖緯度": gpt_reply_json.get("地圖緯度", ""),
            "location_id": gpt_reply_json.get("location_id", ""),
            "Google星等": gpt_reply_json.get("Google星等", ""),
            "google_rating": gpt_reply_json.get("Google星等", ""),
            "google_bad_review": gpt_reply_json.get("google_bad_review", ""),
            "super_bad_review": gpt_reply_json.get("google_super_bad_review", ""),
            "super_bad_reason": gpt_reply_json.get("google_super_bad_reason", ""),
            "super_bad_category": gpt_reply_json.get("google_super_bad_category", "none"),
            "super_bad_score": gpt_reply_json.get("google_super_bad_score", 0),
            "super_bad_count": gpt_reply_json.get("google_super_bad_count", 0),
            "google_review_suspicion_score": gpt_reply_json.get("google_review_suspicion_score", 0),
            "google_review_suspicion_level": gpt_reply_json.get("google_review_suspicion_level", ""),
            "google_review_suspicion_reasons": gpt_reply_json.get("google_review_suspicion_reasons", []),
            "super_bad_pending": False if maps_parse_only else _should_defer_super_bad_scan(google_meta),
            "super_bad_target": msg,
            "google_strategy": _resolve_google_strategy(google_strategy),
            "quota_success": not maps_parse_only,
            "quota_exempt": bool(maps_parse_only),
            "_pending_place_import": {
                "user_id": userId,
                "row": gpt_reply_json,
                "log_context": log_context or {},
                "platform": platform_name,
                "source_url": msg,
            },
        }

    print(f"{platform_name}-2")
    ai_manager = HugginManager()
    food_gate = {"is_food_related": True, "reason": "", "confidence": 1.0}
    if hasattr(ai_manager, "classify_food_content"):
        try:
            food_gate = ai_manager.classify_food_content(
                str(text_to_check),
                platform_name=platform_name,
                line_user_id=userId,
                include_places=True,
            ) or food_gate
        except Exception as err:
            print(f"food content gate failed: {err}")
    if not bool(food_gate.get("is_food_related", False)):
        detailed_message = _detailed_failure_message(
            "餐廳內容辨識",
            "AI 先用整體語意判定這篇內容不像餐廳介紹、食記或餐飲店家資訊，因此不會進入餐廳抽取與 Google Place 查找。",
            "可改貼更明確的餐廳內容、店名、地址或 Google Maps 連結。",
        )
        _log_hoja_event(
            event_type="group_parse_failed_pre_google" if str((log_context or {}).get("chat_type") or "") == "group" else "shared_parse_result",
            status="failed",
            message=detailed_message,
            source_url=msg,
            platform=platform_name,
            context=log_context,
            detail={
                "stage": "food_relevance_gate",
                "reason_code": "not_food_related",
                "reason": str(food_gate.get("reason") or "內容整體語意不像餐飲內容。"),
                "suggestion": "改貼更明確的店名、地址、餐廳介紹或 Google Maps 連結。",
                "confidence": food_gate.get("confidence"),
            },
        )
        return {
            "text": "這篇貼文跟美食無關!!!本狗勾要強烈譴責這樣的糟糕行為!!!",
            "silent_group": str((log_context or {}).get("chat_type") or "") == "group",
        }

    platform_norm = str(platform_name or "").strip().lower()
    # Short-video captions often mention an author or brand beside the real place,
    # so those platforms only fan out when every place matches Google confidently.
    strict_place_match = platform_norm in {"ig", "instagram", "tiktok"}
    carousel_kwargs = {
        "msg": msg,
        "user_id": userId,
        "author": author,
        "text_to_check": str(text_to_check),
        "platform_name": platform_name,
        "google_strategy": google_strategy,
        "quota_line_user_id": quota_line_user_id,
        "log_context": log_context,
        "strict_match": strict_place_match,
    }

    candidates = ai_manager.extract_restaurant_candidates(str(text_to_check), line_user_id=userId, include_places=True)
    carousel_reply = _try_start_place_carousel(candidates, **carousel_kwargs)
    if carousel_reply:
        return carousel_reply

    prepare_to_reply, gpt_reply_json = HugginManager.getGemmniReply(
        ai_manager,
        str(text_to_check),
        line_user_id=userId,
        platform_name=platform_name,
        skip_relevance_gate=True,
    )
    if prepare_to_reply.find("這篇貼文跟美食無關") != -1:
        detailed_message = _detailed_failure_message(
            "餐廳內容辨識",
            "AI 判定這篇內容不像餐廳介紹、店名資訊或食記，因此沒有進入 Google Place 查找。",
            "可改貼更明確的餐廳內容、店名、地址或 Google Maps 連結。",
        )
        _log_hoja_event(
            event_type="group_parse_failed_pre_google" if str((log_context or {}).get("chat_type") or "") == "group" else "shared_parse_result",
            status="failed",
            message=detailed_message,
            source_url=msg,
            platform=platform_name,
            context=log_context,
            detail={
                "stage": "restaurant_detection",
                "reason_code": "not_restaurant",
                "reason": "內容不像餐廳介紹或食記。",
                "suggestion": "改貼更明確的店名、地址、餐廳介紹或 Google Maps 連結。",
            },
        )
        return {
            "text": "這篇貼文跟美食無關!!!本狗勾要強烈譴責這樣的糟糕行為!!!",
            "silent_group": str((log_context or {}).get("chat_type") or "") == "group",
        }
        

    if isinstance(gpt_reply_json, dict):
        shop_name = str(gpt_reply_json.get("店家名稱", "")).strip()
        shop_addr = str(gpt_reply_json.get("店家地址", "")).strip()
        if shop_name and _is_unknown_value(gpt_reply_json.get("原文店家名稱")):
            gpt_reply_json["原文店家名稱"] = shop_name

        # IG 常見情境：第一行是發文者品牌/帳號名稱，非餐廳名
        if platform_norm in {"ig", "instagram"} and _looks_like_author_profile_name(shop_name, author, text_to_check):
            print(f"shop_name looks like author profile, invalidate initial extraction: shop={shop_name} author={author}")
            shop_name = "不知道"
            gpt_reply_json["店家名稱"] = "不知道"

            # 立即改用貼文規則候選回填店名，避免沿用作者品牌名
            for cand in _extract_shop_name_candidates_from_text(str(text_to_check), max_count=8):
                if _is_bad_shop_candidate(cand):
                    continue
                if _looks_like_author_profile_name(cand, author, text_to_check):
                    continue
                gpt_reply_json["店家名稱"] = cand
                shop_name = cand
                print(f"shop_name replaced by rule candidate: {cand}")
                break

        recovered_google_meta = None
        if _is_unknown_value(shop_name) and _is_unknown_value(shop_addr):
            # 退而求其次：再嘗試多地點擷取，能對到兩個以上地點就改走輪播卡
            fallback_candidates = ai_manager.extract_restaurant_candidates(
                str(text_to_check), line_user_id=userId, include_places=True
            )
            carousel_reply = _try_start_place_carousel(fallback_candidates, **carousel_kwargs)
            if carousel_reply:
                return carousel_reply

            # 若 LLM 沒抓到店名/地址，嘗試由貼文標題片段推測店名並向 Google 補全地址
            recovered = _recover_shop_from_text_with_google(
                str(text_to_check),
                google_strategy=google_strategy,
                platform_name=platform_name,
                user_id=userId,
            )
            if recovered:
                recovered_google_meta = recovered.get("google_meta")
                gpt_reply_json["原文店家名稱"] = recovered.get("source_candidate") or ""

                gpt_reply_json["店家名稱"] = recovered.get("shop_name", "")
                gpt_reply_json["店家地址"] = recovered.get("shop_addr", "")
                print(
                    "shop recovery hit: "
                    f"candidate={recovered.get('source_candidate')} "
                    f"shop={recovered.get('shop_name')}"
                )
            else:
                detailed_message = _detailed_failure_message(
                    "從貼文抽餐廳資訊",
                    "有抓到貼文文字，但抽不出可信的店名與地址，也沒有恢復出可拿去查 Google Place 的候選。",
                    "補店名加地址，或改貼資訊更完整的原文。",
                )
                _log_hoja_event(
                    event_type="group_parse_failed_pre_google" if str((log_context or {}).get("chat_type") or "") == "group" else "shared_parse_result",
                    status="failed",
                    message=detailed_message,
                    source_url=msg,
                    platform=platform_name,
                    context=log_context,
                    detail={
                        "stage": "candidate_extraction",
                        "reason_code": "missing_shop_name_and_address",
                        "reason": "貼文文字不足以抽出可信店名與地址。",
                        "suggestion": "補店名與地址，或改貼資訊更完整的貼文。",
                    },
                )
                return {
                    "text": "我有讀到貼文，但店家名稱或地址不完整，先不寫入資料庫。請換一篇有完整店名/地址的貼文。",
                    "silent_group": str((log_context or {}).get("chat_type") or "") == "group",
                }

        shop_name = str(gpt_reply_json.get("店家名稱", shop_name)).strip()
        shop_addr = str(gpt_reply_json.get("店家地址", shop_addr)).strip()

        geo_manager = GeoManager()
        strategy = _resolve_google_strategy(google_strategy)
        google_meta = recovered_google_meta or geo_manager.enrich_restaurant_with_google(
            shop_name=shop_name,
            address=shop_addr,
            strategy=strategy,
            attach_super_bad=False,
            match_context={
                "url": msg,
                "author": str(author or "")[:100],
                "caption": str(text_to_check or "")[:4000],
                "shop_name": shop_name,
                "address": shop_addr,
                "dishes": str(gpt_reply_json.get("推薦餐點") or "")[:500],
                "line_user_id": userId,
            },
        )
        gpt_reply_json["地圖經度"] = google_meta.get("latitude", "Unknown")
        gpt_reply_json["地圖緯度"] = google_meta.get("longitude", "Unknown")
        gpt_reply_json["gmap_link"] = google_meta.get("gmap_link", "Unknown")
        gpt_reply_json["Google星等"] = google_meta.get("rating", "不知道")
        gpt_reply_json["預約方式"] = google_meta.get("reservation_info", "不知道")
        match_status = str(google_meta.get("_google_match_status") or "").strip()
        gpt_reply_json["google_match_status"] = match_status
        google_name = google_meta.get("shop_name")
        if match_status == "selected" and google_name and not _is_unknown_value(google_name):
            original_name = str(gpt_reply_json.get("店家名稱", "")).strip()
            google_name_clean = str(google_name).strip()
            gpt_reply_json["Google店家名稱"] = google_name_clean
            if _is_unknown_value(gpt_reply_json.get("原文店家名稱")) and original_name:
                gpt_reply_json["原文店家名稱"] = original_name
            if _is_unknown_value(original_name):
                gpt_reply_json["店家名稱"] = google_name_clean

        if match_status == "selected" and not gpt_reply_json.get("Google店家名稱") and not _is_unknown_value(gpt_reply_json.get("店家名稱")):
            gpt_reply_json["Google店家名稱"] = gpt_reply_json.get("店家名稱")

        google_addr = google_meta.get("google_address")
        if match_status == "selected" and google_addr and not _is_unknown_value(google_addr):
            gpt_reply_json["Google店家地址"] = google_addr
            if _is_unknown_value(gpt_reply_json.get("店家地址")):
                gpt_reply_json["店家地址"] = google_addr

        if _is_unknown_value(gpt_reply_json.get("店家名稱")) or _is_unknown_value(gpt_reply_json.get("店家地址")):
            gpt_reply_json["店家名稱"] = str(gpt_reply_json.get("店家名稱") or "不知道").strip() or "不知道"
            gpt_reply_json["店家地址"] = str(gpt_reply_json.get("店家地址") or "不知道").strip() or "不知道"

        _merge_conclusion_with_google(gpt_reply_json, google_meta)
        _attach_google_opening_hours(gpt_reply_json, google_meta)
        _attach_detail_fields(gpt_reply_json, google_meta)

        if isinstance(crawl_seed, dict):
            gpt_reply_json["preview_image_url"] = str(crawl_seed.get("preview_image_url") or "").strip()
            raw_path = str(crawl_seed.get("preview_image_path") or "").strip()
            if raw_path and "/" in raw_path:
                raw_path = raw_path.rsplit("/", 1)[-1].strip()
            gpt_reply_json["preview_image_path"] = raw_path

        gpt_reply_json["貼文連結"] = msg
        gpt_reply_json["貼文作者"] = author

        _log_hoja_event(
            event_type="shared_parse_result",
            status="success",
            message=str(gpt_reply_json.get("店家名稱") or "").strip(),
            source_url=msg,
            platform=platform_name,
            context=log_context,
            detail={
                "shop_name": str(gpt_reply_json.get("店家名稱") or "").strip(),
                "shop_address": str(gpt_reply_json.get("店家地址") or "").strip(),
            },
        )
        user_summary = _build_structured_summary(gpt_reply_json)
        return {
            "text": user_summary,
            "place_data": gpt_reply_json,
            "restaurant_data": gpt_reply_json,
            "gmap_link": gpt_reply_json.get("gmap_link"),
            "shop_name": gpt_reply_json.get("店家名稱", ""),
            "reservation_info": gpt_reply_json.get("預約方式", ""),
            "地圖經度": gpt_reply_json.get("地圖經度", ""),
            "地圖緯度": gpt_reply_json.get("地圖緯度", ""),
            "location_id": gpt_reply_json.get("location_id", ""),
            "super_bad_review": gpt_reply_json.get("google_super_bad_review", ""),
            "super_bad_reason": gpt_reply_json.get("google_super_bad_reason", ""),
            "super_bad_category": gpt_reply_json.get("google_super_bad_category", "none"),
            "super_bad_score": gpt_reply_json.get("google_super_bad_score", 0),
            "super_bad_count": gpt_reply_json.get("google_super_bad_count", 0),
            "super_bad_pending": _should_defer_super_bad_scan(google_meta),
            "super_bad_target": (
                gpt_reply_json.get("gmap_link")
                if not _is_unknown_value(gpt_reply_json.get("gmap_link"))
                else f"{shop_name} {shop_addr}".strip()
            ),
            "google_strategy": strategy,
            "quota_success": True,
            "_pending_place_import": {
                "user_id": userId,
                "row": gpt_reply_json,
                "log_context": log_context or {},
                "platform": platform_name,
                "source_url": msg,
            },
        }

    return {"text": prepare_to_reply}

URL_MESSAGE_MAX_LINKS = 10
URL_BATCH_MAX_PLACES = 10
URL_MESSAGE_LIMIT_REPLY = (
    "汪嗚～一次最多只能餵我 10 個連結啦 🐶 "
    "再這樣餵下去，就要跟你收狗糧囉！🦴 請拆成幾則訊息再傳給我～"
)


def _extract_urls(text: str, *, deduplicate=True) -> list:
    urls = [match.rstrip('.,;!') for match in re.findall(
        r"https?://[^\s\u3000<>\"'（()）【】。，、；！？]+", str(text or ''), flags=re.IGNORECASE)]
    return list(dict.fromkeys(urls)) if deduplicate else urls


def _extract_first_url(text: str) -> str:
    return next(iter(_extract_urls(text)), "")


def _looks_like_markdown_document(text: str) -> bool:
    """Return true only for long messages with recognizable Markdown structure."""
    value = str(text or "").strip()
    if len(value) <= 30:
        return False
    patterns = (
        r"(?m)^#{1,6}\s+\S+",
        r"(?m)^\s{0,3}[-*+]\s+\S+",
        r"(?m)^\s{0,3}\d+[.)]\s+\S+",
        r"(?m)^\s{0,3}>\s+\S+",
        r"(?m)^\s{0,3}```",
        r"(?m)^\s*\|?.+\|.+\|?\s*$",
        r"\*\*\S.+?\*\*|__\S.+?__|~~\S.+?~~",
        r"\[[^\]]+\]\(https?://[^)]+\)",
    )
    return any(re.search(pattern, value) for pattern in patterns)


def _create_markdown_document(markdown_text: str, group_id: str, actor_user_id: str, event_id: str) -> str:
    """Create a private group Markdown page through the local web app API."""
    secret = str(os.getenv("HOJA_DOC_API_SECRET") or "").strip()
    if not secret:
        raise RuntimeError("Markdown document API secret is not configured")
    payload = {
        "markdown": str(markdown_text or ""),
        "group_id": str(group_id or ""),
        "actor_user_id": str(actor_user_id or ""),
        "event_id": str(event_id or ""),
    }
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    timestamp = str(int(time.time()))
    signature = hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256).hexdigest()
    response = requests.post(
        os.getenv("HOJA_DOC_API_URL", "http://127.0.0.1:7001/api/docs/internal"),
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Hoja-Timestamp": timestamp,
            "X-Hoja-Signature": signature,
        },
        timeout=4,
    )
    response.raise_for_status()
    result = response.json()
    document_url = str(result.get("url") or "").strip()
    if not document_url:
        raise RuntimeError("Markdown document API returned no URL")
    return document_url


def _safe_table_id(raw: str, prefix: str = "") -> str:
    base = re.sub(r"[^A-Za-z0-9_]", "_", str(raw or ""))
    if not base:
        base = "unknown"
    table_name = f"{prefix}{base}"[:120]
    if table_name and table_name[0].isdigit():
        table_name = f"t_{table_name}"
    return table_name


def _cleanup_multi_select_state():
    now = time.time()
    expired = [sid for sid, state in MULTI_SELECT_STATE.items() if now - state.get("created_at", now) > MULTI_SELECT_TTL_SECONDS]
    for sid in expired:
        MULTI_SELECT_STATE.pop(sid, None)
    _cleanup_multi_select_state_db()


def _build_multi_select_flex(state):
    names = state.get("names", [])
    selected = set(state.get("selected_indexes", []))
    sid = state.get("session_id", "")

    rows = []
    for i, name in enumerate(names):
        mark = "☑" if i in selected else "☐"
        rows.append(
            {
                "type": "button",
                "style": "primary",
                "color": FLEX_COLOR_ACCENT,
                "margin": "sm",
                "height": "sm",
                "action": {
                    "type": "postback",
                    "label": f"{mark} {name[:20]}",
                    "data": f"tg_select|sid={sid}|act=toggle|idx={i}",
                    "displayText": f"切換 {name}",
                },
            }
        )

    footer_buttons = [
        {
            "type": "button",
            "style": "primary",
            "color": FLEX_COLOR_ACCENT,
            "height": "sm",
            "action": {
                "type": "postback",
                "label": "全選",
                "data": f"tg_select|sid={sid}|act=all",
                "displayText": "全選",
            },
        },
        {
            "type": "button",
            "style": "primary",
            "color": FLEX_COLOR_ACCENT,
            "height": "sm",
            "margin": "sm",
            "action": {
                "type": "postback",
                "label": "全不選",
                "data": f"tg_select|sid={sid}|act=none",
                "displayText": "全不選",
            },
        },
        {
            "type": "button",
            "style": "primary",
            "color": FLEX_COLOR_PRIMARY,
            "height": "sm",
            "margin": "sm",
            "action": {
                "type": "postback",
                "label": "收藏已勾選店家",
                "data": f"tg_select|sid={sid}|act=submit",
                "displayText": "收藏已勾選店家",
            },
        }
    ]

    return FlexSendMessage(
        alt_text="請選擇要處理的店家",
        contents={
            "type": "bubble",
            "body": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {"type": "text", "text": "偵測到多家餐廳", "weight": "bold", "size": "md", "color": FLEX_COLOR_TEXT},
                    {"type": "text", "text": "預設已全選，點按可切換。", "size": "sm", "color": FLEX_COLOR_SUBTEXT, "wrap": True},
                    *rows,
                ],
            },
            "footer": {"type": "box", "layout": "vertical", "contents": footer_buttons},
            "styles": {"body": {"backgroundColor": FLEX_COLOR_BG}, "footer": {"backgroundColor": FLEX_COLOR_BG}},
        },
    )


PLACE_CAROUSEL_KIND = "place_carousel"
PLACE_CAROUSEL_MAX_PLACES = 6
PLACE_CAROUSEL_EXPIRED_REPLY = "這組地點卡已過期（30 分鐘），請重新貼一次連結。"
# PlaceType cannot tell a bar from a restaurant, so the header looks at Google's own types first.
PLACE_BAR_TYPES = {"bar", "pub", "wine_bar", "night_club", "cocktail_bar", "brewery"}
PLACE_CAFE_TYPES = {"cafe", "coffee_shop", "tea_house"}
PLACE_BADGES = {
    "bar": ("🍸", "酒吧", "#7A4E7E"),
    "cafe": ("🥐", "咖啡廳", "#8B5E3C"),
    PlaceType.HOTEL: ("🛏️", "飯店", "#2F6E7A"),
    PlaceType.ATTRACTION: ("🏞️", "景點", "#557A54"),
    PlaceType.RESTAURANT: ("🍜", "餐廳", "#A86A2C"),
    PlaceType.UNKNOWN: ("🐾", "地點", "#6A5A45"),
}
PLACE_REPORT_REASONS = (
    ("wrong_place", "店家認錯了"),
    ("wrong_info", "地址或電話錯了"),
    ("wrong_type", "類型分錯了"),
    ("not_in_post", "貼文沒提到這裡"),
    ("other", "其他問題"),
)


def _place_badge(row):
    row = row if isinstance(row, dict) else {}
    primary = str(row.get("primary_type") or "").strip().lower()
    types = [str(value).strip().lower() for value in (row.get("types") or [])]
    if primary in PLACE_BAR_TYPES or (not primary and PLACE_BAR_TYPES.intersection(types)):
        return PLACE_BADGES["bar"]
    if primary in PLACE_CAFE_TYPES or (not primary and PLACE_CAFE_TYPES.intersection(types)):
        return PLACE_BADGES["cafe"]
    place_type = classify_provider_types(primary, types).place_type
    return PLACE_BADGES.get(place_type, PLACE_BADGES[PlaceType.UNKNOWN])


def _place_source_key(row):
    """One post may name several places; each needs its own source identity."""
    row = row if isinstance(row, dict) else {}
    return str(row.get("google_place_id") or row.get("location_id") or "").strip()


def _resolve_post_place(entry, *, msg, author, text_to_check, user_id, google_strategy, strict_match):
    name = str(entry.get("name") or "").strip()
    address = str(entry.get("address") or "").strip()
    if _is_unknown_value(name) and _is_unknown_value(address):
        return None
    google_meta = GeoManager().enrich_restaurant_with_google(
        shop_name=name,
        address=address,
        strategy=_resolve_google_strategy(google_strategy),
        attach_super_bad=False,
        match_context={
            "url": msg,
            "author": str(author or "")[:100],
            "caption": str(text_to_check or "")[:4000],
            "shop_name": name,
            "address": address,
            "dishes": str(entry.get("dishes") or "")[:500],
            "line_user_id": user_id,
        },
    )
    match_status = str(google_meta.get("_google_match_status") or "").strip()
    if strict_match and match_status != "selected":
        return None
    final_name = str(google_meta.get("shop_name") or name or "不知道").strip()
    final_address = str(google_meta.get("google_address") or address or "不知道").strip()
    if _is_unknown_value(final_name) or _is_unknown_value(final_address):
        return None
    row = {
        "店家名稱": final_name,
        "原文店家名稱": name or final_name,
        "Google店家名稱": final_name if match_status == "selected" else "",
        "店家地址": final_address,
        "評語": str(entry.get("comment") or "文章整理").strip(),
        "推薦餐點": str(entry.get("dishes") or "不知道").strip(),
        "Google星等": google_meta.get("rating", "不知道"),
        "預約方式": google_meta.get("reservation_info", "不知道"),
        "地圖經度": google_meta.get("latitude", "Unknown"),
        "地圖緯度": google_meta.get("longitude", "Unknown"),
        "gmap_link": google_meta.get("gmap_link", "Unknown"),
        "google_match_status": match_status,
        "貼文連結": msg,
        "貼文作者": author,
    }
    _merge_conclusion_with_google(row, google_meta)
    _attach_google_opening_hours(row, google_meta)
    _attach_detail_fields(row, google_meta)
    return row


def _resolve_post_places(candidates, *, strict_match, **resolve_kwargs):
    """Look up every candidate on Google in parallel; keep distinct, addressable places."""
    entries = [entry for entry in (candidates or []) if isinstance(entry, dict)][:PLACE_CAROUSEL_MAX_PLACES]
    if not entries:
        return []

    def _resolve(entry):
        try:
            return _resolve_post_place(entry, strict_match=strict_match, **resolve_kwargs)
        except Exception as err:
            print(f"post place lookup failed for {entry.get('name')}: {type(err).__name__}: {err}")
            return None

    with ThreadPoolExecutor(max_workers=min(4, len(entries))) as pool:
        resolved = list(pool.map(_resolve, entries))
    rows, seen = [], set()
    for row in resolved:
        if not row:
            continue
        key = _place_source_key(row)
        if key in seen:
            continue
        seen.add(key)
        rows.append(row)
    return rows


def _try_start_place_carousel(
    candidates,
    *,
    msg,
    user_id,
    author,
    text_to_check,
    platform_name,
    google_strategy=None,
    quota_line_user_id="",
    log_context=None,
    strict_match=False,
):
    """Return a carousel reply when the post resolves to two or more places, else None."""
    if len([entry for entry in (candidates or []) if str((entry or {}).get("name") or "").strip()]) < 2:
        return None
    rows = _resolve_post_places(
        candidates,
        strict_match=strict_match,
        msg=msg,
        author=author,
        text_to_check=text_to_check,
        user_id=user_id,
        google_strategy=google_strategy,
    )
    if len(rows) < 2:
        return None
    _cleanup_multi_select_state()
    sid = uuid.uuid4().hex[:12]
    state = {
        "kind": PLACE_CAROUSEL_KIND,
        "session_id": sid,
        "created_at": time.time(),
        "msg": msg,
        "user_id": user_id,
        "author": author,
        "platform": platform_name,
        "quota_line_user_id": str(quota_line_user_id or "").strip(),
        "log_context": log_context or {},
        "rows": rows,
        "saved": {},
        "notebook_name": _safe_notebook_name((log_context or {}).get("notebook_id")),
    }
    MULTI_SELECT_STATE[sid] = state
    _save_multi_select_state(sid, state)
    _log_hoja_event(
        event_type="shared_parse_result",
        status="multi_place",
        message=f"resolved {len(rows)} places",
        source_url=msg,
        platform=platform_name,
        context=log_context,
        detail={"place_names": [row.get("店家名稱") for row in rows]},
    )
    return {"text": "", "place_carousel_sid": sid}


def _stage_link_preview(reply, *, user_id, source_url, quota_line_user_id="", source_type="user", group_id="", actor_line_user_id=""):
    """Keep parsed link data in an expiring session; never import it here."""
    if not isinstance(reply, dict) or reply.get("place_carousel_sid") or reply.get("multi_select_sid"):
        return reply
    pending = reply.get("_pending_place_import") or {}
    row = pending.get("row") or _reply_place_data(reply)
    if not isinstance(row, dict) or not row or _is_unknown_value(row.get("店家名稱")):
        return reply
    context = dict(pending.get("log_context") or {})
    if not context.get("notebook_id"):
        context["notebook_id"] = _get_current_notebook_id(
            source_type=source_type, user_id=user_id, group_id=group_id)
    context.setdefault("actor_line_user_id", actor_line_user_id or user_id)
    context.setdefault("chat_type", source_type or "user")
    context.setdefault("chat_group_id", group_id or "")
    context.setdefault("source_table_name", user_id)
    row = dict(row)
    row.setdefault("貼文連結", source_url)
    row.setdefault("預約方式", reply.get("reservation_info") or "不知道")
    row.setdefault("gmap_link", reply.get("gmap_link") or "")
    _cleanup_multi_select_state()
    sid = uuid.uuid4().hex[:16]
    state = {"kind": PLACE_CAROUSEL_KIND, "session_id": sid, "created_at": time.time(),
             "msg": source_url, "user_id": user_id, "author": row.get("貼文作者") or "",
             "platform": pending.get("platform") or "link", "quota_line_user_id": quota_line_user_id,
             "log_context": context, "rows": [row], "saved": {},
             "notebook_name": _safe_notebook_name(context["notebook_id"]),
             "quota_exempt": bool(reply.get("quota_exempt"))}
    _save_multi_select_state(sid, state)
    MULTI_SELECT_STATE[sid] = state
    out = dict(reply)
    out.pop("_pending_place_import", None)
    out["place_carousel_sid"] = sid
    return out


@contextmanager
def _place_save_lock(sid):
    """Serialize a preview's save actions across Gunicorn workers."""
    conn = _get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", ("hoja-place-save:" + sid,))
        yield
    finally:
        # Closing this dedicated connection releases the session advisory lock.
        conn.close()


FOOD_PLACE_BADGES = {PLACE_BADGES["bar"], PLACE_BADGES["cafe"], PLACE_BADGES[PlaceType.RESTAURANT]}


def _build_directions_uri(row):
    """Google Maps turn-by-turn link; falls back to the place page when the place is unnamed."""
    name = str(row.get("店家名稱") or "").strip()
    if _is_unknown_value(name):
        return normalize_web_uri(row.get("gmap_link"))
    address = str(row.get("店家地址") or "").strip()
    query = {"api": "1", "destination": name if _is_unknown_value(address) else f"{name} {address}"}
    place_id = str(row.get("google_place_id") or "").strip()
    if place_id:
        query["destination_place_id"] = place_id
    return f"https://www.google.com/maps/dir/?{urlencode(query)}"


def _place_section(title, text, max_lines=None):
    body = {"type": "text", "text": text, "size": "xs", "wrap": True, "color": FLEX_COLOR_SUBTEXT}
    if max_lines:
        body["maxLines"] = max_lines
    return [{"type": "text", "text": title, "weight": "bold", "size": "xs", "margin": "md", "color": FLEX_COLOR_TEXT}, body]


def _fit_notebook_label(prefix, notebook_name):
    """「🦴 收藏到［食記］」: trim the user-chosen name, not the verb, to fit LINE's label limit."""
    name = str(notebook_name or "").strip() or "食記"
    label = f"{prefix}［{name}］"
    if len(label) <= FLEX_BUTTON_LABEL_MAX:
        return label
    budget = FLEX_BUTTON_LABEL_MAX - len(f"{prefix}［…］")
    return f"{prefix}［{name[:budget]}…］"


def _safe_notebook_name(notebook_id):
    try:
        return _notebook_display_name(notebook_id)
    except Exception as err:
        print(f"notebook name lookup failed for {notebook_id}: {type(err).__name__}: {err}")
        return ""


def _build_parking_map_url(row, log_context=None):
    """Coordinate-based map, so it works before the place is saved and for every group member."""
    lat = _parse_float_or_none(row.get("地圖經度"))
    lng = _parse_float_or_none(row.get("地圖緯度"))
    if lat is None or lng is None:
        return ""
    context = log_context or {}
    query = {
        "lat": lat,
        "lng": lng,
        "name": str(row.get("店家名稱") or ""),
        "address": str(row.get("店家地址") or ""),
        "location_id": str(row.get("location_id") or ""),
        "notebook_id": str(context.get("notebook_id") or ""),
    }
    if str(context.get("chat_type") or "") == "group" and context.get("chat_group_id"):
        query.update(chat_context="group", chat_group_id=str(context.get("chat_group_id")))
    return web_url(f"/u/parking?{urlencode({key: value for key, value in query.items() if value != ''})}")


def _public_place_card(row):
    # Build from public fields only, before adding any sender actions or session data.
    public = {key: row.get(key) for key in (
        "店家名稱", "店家地址", "預約方式", "Google星等", "google_rating_count", "rating_count",
        "google_gemini_summary", "Google評價", "primary_type", "types", "google_place_id",
        "地圖經度", "地圖緯度", "推薦餐點",
    )}
    post = normalize_web_uri(row.get("貼文連結"))
    host = urlparse(post).hostname or ""
    if any(host == domain or host.endswith("." + domain) for domain in (
        "instagram.com", "facebook.com", "fb.watch", "threads.net", "threads.com", "tiktok.com",
        "youtube.com", "youtu.be", "xiaohongshu.com", "xhslink.com",
    )):
        public.update(貼文連結=post, 評語=row.get("評語"))
    return _place_card_layout(public)


def _place_card_layout(row, log_context=None):
    emoji, type_label, color = _place_badge(row)
    name = str(row.get("店家名稱") or "不知道").strip()
    address = str(row.get("店家地址") or "不知道").strip()
    phone, website = _extract_contact_parts(row.get("預約方式", ""))
    rating_count = row.get("google_rating_count") or row.get("rating_count")
    body = [
        {"type": "text", "text": name, "weight": "bold", "size": "lg", "wrap": True, "maxLines": 2, "color": FLEX_COLOR_TEXT},
        {"type": "text", "text": _format_google_rating_line(row.get("Google星等"), rating_count), "size": "sm", "color": FLEX_COLOR_SUBTEXT},
        {"type": "separator", "margin": "md", "color": FLEX_COLOR_LINE},
        {"type": "text", "text": f"🏠 {address}", "size": "sm", "wrap": True, "margin": "md", "color": FLEX_COLOR_SUBTEXT},
    ]
    if phone:
        body.append({"type": "text", "text": f"☎️ {phone}", "size": "sm", "color": FLEX_COLOR_SUBTEXT})
    # Post summary and Google's crawled summary stay separate so readers can tell the influencer from the crowd.
    comment = str(row.get("評語") or "").strip()
    if comment and not _is_unknown_value(comment) and comment != "文章整理":
        body.extend(_place_section("📝 貼文總結", comment))
    if (emoji, type_label, color) in FOOD_PLACE_BADGES:
        body.extend(_place_section("👑 推薦餐點", _format_recommended_dishes(row.get("推薦餐點")), max_lines=3))
    gemini_summary = _format_gemini_summary(row.get("google_gemini_summary") or row.get("Google評價"))
    if gemini_summary:
        body.extend(_place_section("💬 Google 評論總結", gemini_summary))

    buttons = []
    post_uri = normalize_web_uri(row.get("貼文連結"))
    if post_uri:
        buttons.append(_place_flex_button({"type": "uri", "label": "📱 原始貼文", "uri": post_uri}, "#FFF1D7", "#805A30"))
    directions_uri = _build_directions_uri(row)
    if directions_uri:
        buttons.append(_place_flex_button({"type": "uri", "label": "➤ 開始導航", "uri": directions_uri}, "#E6F1F8", "#366C87"))
    parking_uri = _build_parking_map_url(row, log_context)
    if parking_uri:
        buttons.append(_place_flex_button({"type": "uri", "label": "🅿️ 停車地圖", "uri": parking_uri}, "#E9F2F5", "#427B91"))
    phone_uri = normalize_phone_uri(phone)
    if phone_uri:
        buttons.append(_place_flex_button({"type": "uri", "label": "☎️ 電話預約", "uri": phone_uri}, "#F1EDFA", "#8B557F"))
    website_uri = normalize_web_uri(website)
    if website_uri:
        # FB pages and booking platforms keep their detected name; a plain official site books online.
        website_label = _website_button_label(website_uri)
        website_label = "🌐 網站預約" if website_label == "打開官網" else website_label
        buttons.append(_place_flex_button({"type": "uri", "label": website_label, "uri": website_uri}, "#EEEAF7", "#7662A1"))
    buttons.append(_booking_preview_button())

    return {
        "type": "bubble",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": color,
            "paddingAll": "md",
            "contents": [{"type": "text", "text": f"{emoji} {type_label}", "weight": "bold", "size": "md", "color": "#FFFFFF"}],
        },
        "body": {"type": "box", "layout": "vertical", "spacing": "sm", "contents": body},
        "footer": {"type": "box", "layout": "vertical", "spacing": "sm", "contents": buttons},
        "styles": {"body": {"backgroundColor": FLEX_COLOR_BG}, "footer": {"backgroundColor": FLEX_COLOR_BG}},
    }


def _build_place_bubble(row, index, sid, saved=False, notebook_name="", log_context=None):
    bubble = _place_card_layout(row, log_context)
    name = str(row.get("店家名稱") or "不知道").strip()
    save_action = {
        "type": "postback",
        "label": "✅ 已收藏" if saved else _fit_notebook_label("🦴 收藏到", notebook_name),
        "data": f"tg_place|sid={sid}|act=save|idx={index}",
        "displayText": f"加入收藏：{name}"[:300],
    }
    buttons = [_place_flex_button(save_action, "#FFF1D7", "#805A30") if saved
               else _place_flex_button(save_action, "#E28B2E")]
    buttons.extend(bubble["footer"]["contents"])
    share = share_action(name, row, row.get("gmap_link"), _public_place_card(row))
    if share:
        buttons.append(_place_flex_button(share, "#E3F5E9", "#23754B"))
    buttons.append(_place_flex_button(
        {"type": "postback", "label": "🚩 回報錯誤",
         "data": f"tg_report|sid={sid}|idx={index}", "displayText": "回報錯誤"},
        "#FFF1EE", "#A65655"))

    bubble["footer"]["contents"] = buttons
    return bubble


def _build_place_carousel_flex(state):
    sid = str(state.get("session_id") or "")
    rows = list(state.get("rows") or [])
    saved = state.get("saved") or {}
    notebook_name = str(state.get("notebook_name") or "")
    log_context = state.get("log_context") or {}
    names = "、".join(str(row.get("店家名稱") or "") for row in rows)
    bubbles = [_build_place_bubble(row, index, sid, saved=str(index) in saved,
                                   notebook_name=notebook_name, log_context=log_context)
               for index, row in enumerate(rows)]
    all_saved = bool(rows) and all(str(index) in saved for index in range(len(rows)))
    return FlexSendMessage(
        alt_text=f"找到 {len(rows)} 個地點：{names}"[:400],
        contents=bubbles[0] if len(bubbles) == 1 and not state.get("batch_links") else {"type": "carousel", "contents": bubbles},
        quick_reply=QuickReply(
            items=[
                QuickReplyButton(
                    action=PostbackAction(
                        label="✅ 已收藏" if all_saved else _fit_notebook_label("🦴 收藏到" if len(rows) == 1 else "🦴 全部收藏到", notebook_name),
                        data=f"tg_place|sid={sid}|act=save|idx=0" if len(rows) == 1 else f"tg_place|sid={sid}|act=save_all",
                        display_text="收藏這個地點" if len(rows) == 1 else "全部收藏",
                    )
                )
            ]
        ),
    )


def _parse_postback_kv(postback_data):
    kv = {}
    for part in str(postback_data or "").split("|")[1:]:
        if "=" in part:
            key, value = part.split("=", 1)
            kv[key] = value
    return kv


def _load_place_carousel_state(sid, user_id):
    """Return (state, error_reply); a carousel only serves the chat it was sent to."""
    state = _get_multi_select_state(sid)
    if not isinstance(state, dict) or state.get("kind") != PLACE_CAROUSEL_KIND:
        return None, PLACE_CAROUSEL_EXPIRED_REPLY
    if time.time() - float(state.get("created_at") or 0) > MULTI_SELECT_TTL_SECONDS:
        return None, PLACE_CAROUSEL_EXPIRED_REPLY
    if str(state.get("user_id") or "") != str(user_id or ""):
        return None, "這組地點卡屬於別的聊天室喔。"
    return state, ""


def handle_place_carousel_postback(kv, callback_context):
    sid = str(kv.get("sid") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sid):
        return [TextSendMessage(PLACE_CAROUSEL_EXPIRED_REPLY)]
    with _place_save_lock(sid):
        return _save_place_preview(kv, callback_context)


def _save_place_preview(kv, callback_context):
    """Save only after a button action, reloading state under the session lock."""
    sid = str(kv.get("sid") or "").strip()
    act = str(kv.get("act") or "").strip()
    state, error_reply = _load_place_carousel_state(sid, callback_context.get("user_id"))
    if not state:
        return [TextSendMessage(error_reply)]
    context = state.get("log_context") or {}
    if context.get("notebook_id"):
        conn = _get_db_connection()
        try:
            require_access(conn, callback_context.get("actor_line_user_id") or callback_context.get("user_id"),
                           context["notebook_id"], trusted_group_id=callback_context.get("chat_group_id", "")
                           if callback_context.get("chat_type") == "group" else "")
        finally:
            conn.close()
    rows = list(state.get("rows") or [])
    saved = dict(state.get("saved") or {})
    if act == "save":
        try:
            requested = [int(kv.get("idx", ""))]
        except ValueError:
            requested = []
        requested = [index for index in requested if 0 <= index < len(rows)]
        if not requested:
            return [TextSendMessage(PLACE_CAROUSEL_EXPIRED_REPLY)]
    elif act == "save_all":
        requested = list(range(len(rows)))
    else:
        return [TextSendMessage(PLACE_CAROUSEL_EXPIRED_REPLY)]

    pending_indexes = [index for index in requested if str(index) not in saved]
    if pending_indexes and not state.get("batch_links") and not state.get("quota_charged") and not state.get("quota_exempt"):
        quota_available, _charged = _reserve_daily_link_quota(state.get("quota_line_user_id", ""))
        if not quota_available:
            return [TextSendMessage(DAILY_NLP_LIMIT_EXCEEDED_REPLY)]
        state["quota_charged"] = True

    log_context = dict(state.get("log_context") or {})
    actor = str(callback_context.get("actor_line_user_id") or "").strip()
    if actor:
        log_context["actor_line_user_id"] = actor
    log_context["chat_type"] = callback_context.get("chat_type") or "user"
    log_context["chat_group_id"] = callback_context.get("chat_group_id") or ""

    notebook_label = str(state.get("notebook_name") or "").strip() or "食記"
    lines, confirmations, saved_rows = [], [], []
    exhausted_sources = set()
    for index in requested:
        row = rows[index]
        name = str(row.get("店家名稱") or "這個地點").strip()
        if str(index) in saved:
            lines.append(f"✅ {name} 已經收藏過囉！")
            continue
        source_url = row.get("_batch_source_url") or state.get("msg") or ""
        if state.get("batch_links") and not row.get("_batch_quota_exempt"):
            if source_url in exhausted_sources:
                continue
            charged_sources = state.setdefault("quota_charged_sources", [])
            if source_url not in charged_sources:
                quota_available, _charged = _reserve_daily_link_quota(state.get("quota_line_user_id", ""))
                if not quota_available:
                    lines.append(DAILY_NLP_LIMIT_EXCEEDED_REPLY)
                    exhausted_sources.add(source_url)
                    continue
                charged_sources.append(source_url)
        pending_sid = (state.get("pending_type_sessions") or {}).get(str(index))
        pending_state = _get_pending_text_state(pending_sid) if pending_sid else None
        if pending_state and _confirmation_context_matches(pending_state, callback_context):
            confirmations.append(build_place_type_confirmation(
                f"請選擇「{name}」的地點類型後再收藏。", f"tg_type|sid={pending_sid}"))
            continue
        reply = {
            "_pending_place_import": {
                "user_id": state.get("user_id"),
                "row": row,
                "log_context": log_context,
                "platform": row.get("_batch_platform") or state.get("platform") or "",
                "source_url": source_url,
                "source_place_key": _place_source_key(row),
                "preview_session_id": sid,
                "preview_index": index,
            }
        }
        try:
            confirmation = _finalize_pending_place_import(reply)
        except Exception as err:
            traceback.print_exc()
            print(f"place carousel save failed for {name}: {type(err).__name__}: {err}")
            lines.append(f"⚠️ {name} 儲存失敗，請稍後再試")
            continue
        if confirmation is not None:
            state.setdefault("pending_type_sessions", {})[str(index)] = reply.get("type_confirmation_sid")
            confirmations.append(confirmation)
            continue
        result = reply.get("import_result")
        saved[str(index)] = str(getattr(result, "place_id", "") or "")
        saved_rows.append(row)
        if result is not None and result.is_notebook_duplicate:
            lines.append(f"✅ {name} 已經在［{notebook_label}］裡囉！")
        else:
            lines.append(f"🦴 已收藏到［{notebook_label}］：{name}")
        # Warm the parking cache so the 🅿️ map opens instantly next time.
        threading.Thread(
            target=_prefetch_parking_cache_for_reply,
            args=(state.get("user_id"), row),
            daemon=True,
        ).start()

    state["saved"] = saved
    MULTI_SELECT_STATE[sid] = state
    _save_multi_select_state(sid, state)

    messages = []
    if lines:
        text = "\n".join(lines)
        journal_url = _place_carousel_journal_url(saved_rows, log_context)
        if journal_url:
            text += f"\n\n打開食記看看 👉 {journal_url}"
        messages.append(TextSendMessage(text))
    # LINE accepts at most five messages per reply.
    messages.extend(confirmations[: 5 - len(messages)])
    if saved_rows and len(messages) < 5:
        messages.append(_build_place_carousel_flex(state))
    return messages


def _place_carousel_journal_url(saved_rows, log_context):
    if not saved_rows:
        return ""
    notebook_id = str(log_context.get("notebook_id") or "").strip()
    if len(saved_rows) == 1:
        chat_type = str(log_context.get("chat_type") or "").strip()
        detail_url = _build_restaurant_detail_url(
            str(log_context.get("actor_line_user_id") or log_context.get("source_table_name") or "").strip(),
            saved_rows[0].get("location_id", ""),
            notebook_id=notebook_id,
            chat_context=chat_type if chat_type == "group" else "",
            chat_group_id=str(log_context.get("chat_group_id") or "") if chat_type == "group" else "",
        )
        if detail_url:
            return detail_url
    return _build_food_journal_url(saved_rows[0], notebook_id=notebook_id)


def handle_place_report_postback(kv, callback_context):
    """First tap asks why; the reason tap files the report for review."""
    target = {key: str(kv[key]).strip() for key in ("sid", "idx", "pid", "shared") if str(kv.get(key) or "").strip()}
    if not target:
        return [TextSendMessage("找不到要回報的地點，請從地點卡片重新點一次。")]
    reasons = dict(PLACE_REPORT_REASONS)
    reason = str(kv.get("r") or "").strip()
    base = "tg_report|" + "|".join(f"{key}={value}" for key, value in target.items())
    if not reason:
        return [
            TextSendMessage(
                "哪裡不對呢？選一個原因，貪吃狗會去修 🐶",
                quick_reply=QuickReply(
                    items=[
                        QuickReplyButton(
                            action=PostbackAction(label=label, data=f"{base}|r={code}", display_text=f"回報：{label}")
                        )
                        for code, label in PLACE_REPORT_REASONS
                    ]
                ),
            )
        ]
    if reason not in reasons:
        return [TextSendMessage("請從選單選擇回報原因。")]

    place, source_url, platform, author = {}, "", "line_report", ""
    if "sid" in target:
        state, _error = _load_place_carousel_state(target["sid"], callback_context.get("user_id"))
        try:
            index = int(target.get("idx", ""))
        except ValueError:
            index = -1
        rows = list((state or {}).get("rows") or [])
        if 0 <= index < len(rows):
            row = rows[index]
            place = {
                "name": row.get("店家名稱"),
                "post_name": row.get("原文店家名稱"),
                "address": row.get("店家地址"),
                "google_place_id": row.get("google_place_id"),
                "gmap_link": row.get("gmap_link"),
                "primary_type": row.get("primary_type"),
                "types": row.get("types"),
                "match_status": row.get("google_match_status"),
                "place_id": (state.get("saved") or {}).get(str(index), ""),
            }
            source_url = str(state.get("msg") or "")
            platform = str(state.get("platform") or platform)
            author = str(state.get("author") or "")
    if "shared" in target:
        shared = load_card(target["shared"])
        if not shared:
            return [TextSendMessage("找不到要回報的分享地點。")]
        place = {"name": shared["name"], "address": shared["address"], "gmap_link": shared["map"]}
        source_url = shared["map"]
    if "pid" in target:
        place["place_id"] = target["pid"]

    payload = {
        "kind": "user_report",
        "reason": reason,
        "reason_label": reasons[reason],
        "target": target,
        "place": place,
        "reporter": {
            key: str(callback_context.get(key) or "")
            for key in ("user_id", "actor_line_user_id", "chat_type", "chat_group_id")
        },
    }
    try:
        queued = _enqueue_codex_review(
            str(callback_context.get("actor_line_user_id") or callback_context.get("user_id") or ""),
            source_url,
            platform,
            author,
            payload,
            0.0,
        )
    except Exception as err:
        print(f"place report enqueue failed: {type(err).__name__}: {err}")
        queued = False
    if not queued:
        return [TextSendMessage("回報暫時送不出去，請稍後再試一次 🙏")]
    _log_hoja_event(
        event_type="place_report",
        status=reason,
        message=str(place.get("name") or place.get("place_id") or ""),
        source_url=source_url,
        platform=platform,
        context=_build_event_log_context(
            str(callback_context.get("user_id") or ""),
            source_type=str(callback_context.get("chat_type") or ""),
            group_id=str(callback_context.get("chat_group_id") or ""),
            actor_line_user_id=str(callback_context.get("actor_line_user_id") or ""),
        ),
        detail=payload,
    )
    return [TextSendMessage("收到回報，謝謝你！貪吃狗會盡快修正 🐶")]


def _parse_tanchigou_draw_command(text: str):
    return parse_tanchigou_draw_command(text)


def _handle_group_draw_command(user_id: str, command: dict, notebook_id: str = ""):
    return handle_group_draw_command(user_id, command, notebook_id=notebook_id)


def _normalize_hoja_command_text(text: str) -> str:
    raw = str(text or "")
    suffix = None

    if raw.startswith("/"):
        suffix = raw[1:]
    elif raw.startswith("貪吃狗"):
        suffix = raw[len("貪吃狗"):]
    else:
        m = re.match(r"(?i)^hoja", raw)
        if m:
            suffix = raw[m.end():]

    if suffix is None:
        return raw

    suffix = suffix.strip()
    if suffix == "？":
        suffix = "?"
    if suffix.startswith(("!", "！")):
        suffix = suffix[1:]

    return f"{HOJA_PREFIX_INTERNAL}{suffix}".replace("!", "！")


def _looks_like_hoja_command_candidate(text: str) -> bool:
    raw = str(text or "")
    return raw.startswith("/") or raw.startswith("貪吃狗") or bool(re.match(r"(?i)^hoja", raw))


def _build_hoja_command_map():
    command_map = {}
    for spec in HOJA_COMMAND_SPECS:
        for suffix in spec["suffixes"]:
            command_map[f"{HOJA_PREFIX_INTERNAL}{suffix}"] = spec["action"]
    return command_map


HOJA_COMMAND_MAP = _build_hoja_command_map()


def _parse_hoja_command(text: str):
    raw = str(text or "")
    normalized = _normalize_hoja_command_text(raw)
    action = HOJA_COMMAND_MAP.get(normalized)
    if not action:
        return None
    return {
        "action": action,
        "normalized_text": normalized,
        "raw_text": raw,
    }


def _build_help_section(title: str, pairs):
    rows = [
        {"type": "text", "text": title, "weight": "bold", "size": "lg", "color": FLEX_COLOR_TEXT},
    ]
    for idx, pair in enumerate(pairs, start=1):
        rows.append(
            {
                "type": "text",
                "text": f"{idx}. {pair['title']}",
                "size": "sm",
                "color": FLEX_COLOR_SUBTEXT,
                "margin": "md" if idx > 1 else "sm",
            }
        )
        for button in pair["buttons"]:
            rows.append(
                {
                    "type": "button",
                    "style": "primary",
                    "color": FLEX_COLOR_PRIMARY,
                    "height": "sm",
                    "margin": "sm",
                    "action": MessageAction(label=button["label"][:20], text=button["text"]),
                }
            )
    return {
        "type": "bubble",
        "styles": {
            "body": {"backgroundColor": FLEX_COLOR_BG, "separator": False},
            "footer": {"backgroundColor": FLEX_COLOR_BG},
        },
        "body": {"type": "box", "layout": "vertical", "contents": rows},
    }


def _build_help_section_with_note(title: str, pairs, note_lines):
    section = _build_help_section(title, pairs)
    body_contents = section.get("body", {}).get("contents", [])
    if note_lines:
        body_contents.append(
            {
                "type": "text",
                "text": "備註",
                "size": "sm",
                "weight": "bold",
                "margin": "lg",
                "color": FLEX_COLOR_TEXT,
            }
        )
        for line in note_lines:
            body_contents.append(
                {
                    "type": "text",
                    "text": str(line),
                    "size": "xs",
                    "wrap": True,
                    "margin": "sm",
                    "color": FLEX_COLOR_SUBTEXT,
                }
            )
    return section


def _match_semantic_command_candidates(text: str):
    raw = str(text or "").strip().lower()
    if not raw:
        return []
    candidates = []
    for action, hints in SEMANTIC_COMMAND_HINTS.items():
        for hint in hints:
            normalized_hint = str(hint or "").strip().lower()
            if normalized_hint and normalized_hint in raw:
                if action not in candidates:
                    candidates.append(action)
                break
    return candidates


def _parse_semantic_hoja_command(text: str, source_type: str = "", actor_line_user_id: str = ""):
    raw = str(text or "").strip()
    if not raw or _extract_first_url(raw):
        return None
    if source_type == "group":
        return None
    candidates = _match_semantic_command_candidates(raw)
    if not candidates:
        return None

    if len(candidates) == 1:
        return {"action": candidates[0], "normalized_text": raw, "raw_text": raw, "semantic": True}

    if not actor_line_user_id:
        return None
    try:
        ai_manager = HugginManager()
        result = ai_manager.classify_command_intent(raw, candidates, line_user_id=actor_line_user_id)
        action = str(result.get("action", "none") or "none").strip()
        confidence = float(result.get("confidence", 0) or 0)
        threshold = 0.72 if source_type != "group" else 0.9
        if action in candidates and confidence >= threshold:
            return {"action": action, "normalized_text": raw, "raw_text": raw, "semantic": True}
    except Exception as err:
        print(f"semantic hoja command parse failed: {err}")
    return None


def _build_hoja_help_flex(source_type: str = ""):
    general_pairs_page_1 = [
        {"title": "顯示可用指令", "buttons": [{"label": "貪吃狗!怎麼用？", "text": "貪吃狗！怎麼用？"}, {"label": "/?", "text": "/?"}]},
        {"title": "打開當前食記", "buttons": [{"label": "貪吃狗!打開食記", "text": "貪吃狗!打開食記"}, {"label": "/open", "text": "/open"}]},
        {"title": "創建新食記", "buttons": [{"label": "貪吃狗!新食記", "text": "貪吃狗!新食記"}, {"label": "/create", "text": "/create"}]},
    ]
    general_pairs_page_2 = [
        {"title": "變更當前食記", "buttons": [{"label": "貪吃狗!變更食記", "text": "貪吃狗!變更食記"}, {"label": "/change", "text": "/change"}]},
        {"title": "從當前食記抽一家", "buttons": [{"label": "貪吃狗!抽籤", "text": "貪吃狗！抽籤"}, {"label": "/draw", "text": "/draw"}]},
    ]
    group_pairs = [
        {"title": "啟動群組互動", "buttons": [{"label": "貪吃狗!啟動", "text": "貪吃狗啟動"}, {"label": "/s", "text": "/s"}]},
        {"title": "暫停群組互動", "buttons": [{"label": "貪吃狗!閉嘴", "text": "貪吃狗閉嘴"}, {"label": "/q", "text": "/q"}]},
    ]
    contents = [
        _build_help_section("Hoja指令列表(1/2)", general_pairs_page_1),
        _build_help_section_with_note(
            "Hoja指令列表(2/2)",
            general_pairs_page_2,
            [
                "1. 上下兩個指令的功能完全一致，打短的比較方便",
                "2. 當群組中有複數個LineBot，簡短指令可能造成誤判",
            ],
        ),
    ]
    contents[1]["footer"] = {
        "type": "box",
        "layout": "vertical",
        "contents": [_booking_preview_button()],
    }
    if source_type == "group":
        contents.append(_build_help_section("Hoja群組專屬指令列表", group_pairs))

    return FlexSendMessage(
        alt_text="Hoja 使用說明",
        contents={
            "type": "carousel",
            "contents": contents,
        },
    )


def _build_onboarding_bubble(title: str, lines, footer_button: dict = None):
    body_contents = [
        {"type": "text", "text": title, "weight": "bold", "size": "xl", "color": FLEX_COLOR_TEXT, "wrap": True},
    ]
    for idx, line in enumerate(lines):
        body_contents.append(
            {
                "type": "text",
                "text": str(line),
                "size": "sm",
                "color": FLEX_COLOR_SUBTEXT,
                "wrap": True,
                "margin": "md" if idx == 0 else "sm",
            }
        )

    bubble = {
        "type": "bubble",
        "styles": {
            "body": {"backgroundColor": FLEX_COLOR_BG},
            "footer": {"backgroundColor": FLEX_COLOR_BG},
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "contents": body_contents,
        },
    }

    if footer_button:
        bubble["footer"] = {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": footer_button.get("color") or FLEX_COLOR_PRIMARY,
                    "height": "sm",
                    "action": footer_button.get("action"),
                }
            ],
        }

    return bubble


def _build_hoja_onboarding_flex(source_type: str = ""):
    return FlexSendMessage(
        alt_text="貪吃狗使用說明",
        contents={
            "type": "bubble",
            "styles": {
                "body": {"backgroundColor": FLEX_COLOR_BG},
                "footer": {"backgroundColor": FLEX_COLOR_BG},
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {
                        "type": "text",
                        "text": "貪吃狗使用說明",
                        "weight": "bold",
                        "size": "xl",
                        "color": FLEX_COLOR_TEXT,
                    },
                    {
                        "type": "text",
                        "text": "完整使用方式都整理在這份說明書，點一下就可以直接打開。",
                        "wrap": True,
                        "size": "sm",
                        "margin": "md",
                        "color": FLEX_COLOR_SUBTEXT,
                    },
                    {
                        "type": "text",
                        "text": "若是群組使用，也可以把這份連結直接分享給其他成員。",
                        "wrap": True,
                        "size": "sm",
                        "margin": "sm",
                        "color": FLEX_COLOR_SUBTEXT,
                    },
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {
                        "type": "button",
                        "style": "primary",
                        "color": FLEX_COLOR_PRIMARY,
                        "height": "sm",
                        "action": {
                            "type": "uri",
                            "label": "打開使用說明書",
                            "uri": "https://hackmd.io/@-Y1xGoSSQ26RJOmtUnjAJg/H18KdknqZg",
                        },
                    }
                ],
            },
        },
    )


def _build_open_current_notebook_flexes(
    notebook_name: str = "",
    notebook_id: str = "",
    source_type: str = "",
    group_id: str = "",
):
    tutorial_image_url = web_url("/u/help-images/1-intro-location.png")
    current_name = str(notebook_name or "").strip() or "未命名食記"
    direct_uri = web_url("/u/direct")
    query_parts = []
    notebook_id = str(notebook_id or "").strip()
    if notebook_id:
        query_parts.append(f"notebook_id={quote(notebook_id)}")
    if source_type == "group" and group_id:
        query_parts.append("chat_context=group")
        query_parts.append(f"chat_group_id={quote(str(group_id))}")
    elif source_type == "user":
        query_parts.append("chat_context=user")
    if query_parts:
        direct_uri = f"{direct_uri}?{'&'.join(query_parts)}"
    open_journal_flex = FlexSendMessage(
        alt_text="當前食記",
        contents={
            "type": "bubble",
            "styles": {"body": {"backgroundColor": FLEX_COLOR_BG}},
            "body": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {"type": "text", "text": "當前食記", "weight": "bold", "size": "xl", "color": FLEX_COLOR_TEXT},
                    {
                        "type": "text",
                        "text": f"打開「{current_name}」",
                        "size": "sm",
                        "color": FLEX_COLOR_SUBTEXT,
                        "wrap": True,
                        "margin": "md",
                    },
                    {
                        "type": "button",
                        "style": "primary",
                        "color": FLEX_COLOR_PRIMARY,
                        "height": "sm",
                        "margin": "lg",
                        "action": {
                            "type": "uri",
                            "label": f"打開{current_name}"[:40],
                            "uri": direct_uri,
                        },
                    },
                ],
            }
        },
    )

    tutorial_flex = FlexSendMessage(
        alt_text="發送座標來打開個人食記",
        contents={
            "type": "bubble",
            "styles": {"body": {"backgroundColor": FLEX_COLOR_BG}},
            "hero": {
                "type": "image",
                "url": tutorial_image_url,
                "size": "full",
                "aspectRatio": "20:12",
                "aspectMode": "cover",
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {"type": "text", "text": "發送座標來打開個人食記", "weight": "bold", "size": "xl", "color": FLEX_COLOR_TEXT},
                    {
                        "type": "text",
                        "text": 'Hoja推薦的使用方式: 透過發送"位置資訊"開啟食記，食記會以你發送的位置為中心點，列出附近的記錄喔!',
                        "wrap": True,
                        "size": "sm",
                        "margin": "md",
                        "color": FLEX_COLOR_SUBTEXT,
                    },
                ],
            }
        },
    )

    return [open_journal_flex, tutorial_flex]


def _format_notebook_label(notebook: dict) -> str:
    notebook_type = str(notebook.get("notebook_type") or "").strip()
    notebook_name = str(notebook.get("notebook_name") or "").strip() or "未命名食記"
    prefix = "群組" if notebook_type == "group" else "個人"
    return f"[{prefix}] {notebook_name}"


def _build_change_current_notebook_flex(notebooks, source_type: str):
    if not notebooks:
        return TextSendMessage("目前沒有可切換的食記。")

    rows = [
        {"type": "text", "text": "選擇當前食記", "weight": "bold", "size": "md", "color": FLEX_COLOR_TEXT},
        {
            "type": "text",
            "text": "群組中只會列出群組食記；個人聊天室可切換所有可用食記。",
            "size": "xs",
            "color": FLEX_COLOR_SUBTEXT,
            "wrap": True,
            "margin": "sm",
        },
    ]
    for notebook in notebooks[:10]:
        notebook_id = str(notebook.get("notebook_id") or "").strip()
        rows.append(
            {
                "type": "button",
                "style": "primary",
                "color": FLEX_COLOR_PRIMARY,
                "height": "sm",
                "margin": "md",
                "action": {
                    "type": "postback",
                    "label": _format_notebook_label(notebook)[:40],
                    "data": f"hoja_notebook|act=switch|notebook_id={notebook_id}",
                    "displayText": "貪吃狗！變更當前食記",
                },
            }
        )

    return FlexSendMessage(
        alt_text="選擇當前食記",
        contents={"type": "bubble", "styles": {"body": {"backgroundColor": FLEX_COLOR_BG}}, "body": {"type": "box", "layout": "vertical", "contents": rows}},
    )


def _fetch_notebook_vote_rows(table_name: str, limit: int = 10):
    conn = _get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    SELECT shop_name, address, gmap_link
                    FROM {}
                    WHERE COALESCE(NULLIF(BTRIM(shop_name), ''), '') <> ''
                    ORDER BY shop_name ASC
                    LIMIT %s
                    """
                ).format(sql.Identifier(table_name)),
                (int(limit),),
            )
            return cur.fetchall() or []
    except Exception as err:
        print(f"fetch notebook vote rows failed: {err}")
        return []
    finally:
        conn.close()


def _build_vote_flex_from_notebook(notebook: dict):
    rows = _fetch_notebook_vote_rows(str(notebook.get("source_table_name") or "").strip(), limit=8)
    if not rows:
        return TextSendMessage("目前沒有可投票的食記")
    poll_url = _build_poll_webapp_url(notebook, entry="active")
    overview_url = _build_poll_webapp_url(notebook)
    return FlexSendMessage(
        alt_text="群組餐廳投票",
        contents={
            "type": "bubble",
            "size": "giga",
            "styles": {
                "header": {"backgroundColor": "#a7c2d3"},
                "body": {"backgroundColor": "#ffffff"},
                "footer": {"backgroundColor": "#ffffff"},
            },
            "header": {
                "type": "box",
                "layout": "vertical",
                "paddingAll": "28px",
                "contents": [
                    {"type": "text", "text": "🗳️", "align": "center", "size": "5xl"},
                    {"type": "text", "text": "Hoja 投票", "align": "center", "weight": "bold", "size": "lg", "color": "#ffffff", "margin": "md"},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "paddingAll": "20px",
                "spacing": "md",
                "contents": [
                    {"type": "text", "text": f"[投票] {str(notebook.get('notebook_name') or '未命名食記')}", "weight": "bold", "size": "xl", "wrap": True, "color": FLEX_COLOR_TEXT},
                    {"type": "text", "text": "請前往投票頁面查看目前候選、即時結果與投票狀態。", "size": "md", "wrap": True, "color": FLEX_COLOR_SUBTEXT},
                    {
                        "type": "button",
                        "style": "primary",
                        "color": FLEX_COLOR_PRIMARY,
                        "height": "sm",
                        "margin": "sm",
                        "action": {"type": "uri", "label": "立即投票", "uri": poll_url},
                    },
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "paddingAll": "0px",
                "contents": [
                    {
                        "type": "button",
                        "style": "link",
                        "height": "sm",
                        "action": {"type": "uri", "label": "投票總覽", "uri": overview_url},
                    }
                ],
            },
        },
    )


def _consume_pending_notebook_name(
    text: str,
    source_type: str,
    user_id: str,
    group_id: str = "",
    group_name: str = "",
    actor_line_user_id: str = "",
):
    owner_key = _current_notebook_owner_key(source_type, user_id, group_id)
    pending = _get_pending_notebook_state(owner_key)
    if not pending:
        return None

    proposed_name = str(text or "").strip()
    if not proposed_name:
        return TextSendMessage("新食記名稱不能空白，請直接回我你想要的食記名稱。")

    final_name = _build_unique_notebook_name_for_chat(source_type, user_id, proposed_name, group_id=group_id)
    notebook = _create_new_notebook_for_chat(
        source_type,
        user_id,
        desired_name=final_name,
        group_id=group_id,
        group_name=group_name,
        member_line_user_id=actor_line_user_id,
    )
    _delete_pending_notebook_state(owner_key)

    notebook_name = str((notebook or {}).get("notebook_name") or final_name).strip()
    if notebook_name != proposed_name:
        return TextSendMessage(
            f"原本名稱重複，已自動命名為「{notebook_name}」，並設為這個 chat 的當前食記。"
        )
    return TextSendMessage(f"已建立新食記「{notebook_name}」，並設為這個 chat 的當前食記。")


def _handle_hoja_command(
    command: dict,
    source_type: str,
    user_id: str,
    group_id: str = "",
    group_name: str = "",
    actor_line_user_id: str = "",
):
    action = str((command or {}).get("action") or "").strip()

    if action == HOJA_ACTION_SHOW_HELP:
        return _build_hoja_help_flex(source_type=source_type)

    if action == HOJA_ACTION_ACTIVATE:
        if source_type == "group" and group_id:
            _set_group_reply_enabled(group_id, True)
            return TextSendMessage("Hoja 已啟動，這個群組現在可以叫我做事。")
        return TextSendMessage("Hoja 已啟動，現在可以開始整理食記。")

    if action == HOJA_ACTION_MUTE:
        if source_type == "group" and group_id:
            _set_group_reply_enabled(group_id, False)
            return TextSendMessage('Hoja 收到，本群先安靜。\n輸入"貪吃狗!啟動"或"/s" 來重新讓Hoja幫你記錄美食~')
        return TextSendMessage("Hoja 收到，我先安靜待命。")

    if action == HOJA_ACTION_NEW_NOTEBOOK:
        owner_key = _current_notebook_owner_key(source_type, user_id, group_id)
        _save_pending_notebook_state(
            owner_key,
            {
                "source_type": source_type,
                "user_id": user_id,
                "group_id": group_id,
                "group_name": group_name,
                "created_at": time.time(),
            },
        )
        return TextSendMessage("新食記要叫什麼名字？請直接回覆名稱，不能空白。")

    if action == HOJA_ACTION_SHOW_CURRENT:
        notebook_id = _get_current_notebook_id(source_type, user_id, group_id=group_id, group_name=group_name)
        notebook = _lookup_notebook_by_id(notebook_id) or {"notebook_name": notebook_id, "notebook_id": notebook_id}
        return TextSendMessage(
            "目前的當前食記是：\n"
            f"{_format_notebook_label(notebook)}\n"
            # f"ID: {str(notebook.get('notebook_id') or notebook_id)}"
        )

    if action == HOJA_ACTION_OPEN_CURRENT:
        notebook_id = _get_current_notebook_id(source_type, user_id, group_id=group_id, group_name=group_name)
        notebook = _lookup_notebook_by_id(notebook_id) or {"notebook_name": notebook_id, "notebook_id": notebook_id}
        return _build_open_current_notebook_flexes(
            str(notebook.get("notebook_name") or "").strip(),
            str(notebook.get("notebook_id") or notebook_id).strip(),
            source_type=source_type,
            group_id=group_id,
        )

    if action == HOJA_ACTION_CHANGE_CURRENT:
        notebooks = _list_selectable_notebooks(source_type, user_id, group_id=group_id, group_name=group_name)
        return _build_change_current_notebook_flex(notebooks, source_type)

    if action == HOJA_ACTION_CREATE_VOTE:
        if source_type != "group" or not group_id:
            return TextSendMessage("此功能僅限群組使用")
        notebook_id = _get_current_notebook_id(source_type, user_id, group_id=group_id, group_name=group_name)
        notebook = _lookup_notebook_by_id(notebook_id)
        if not notebook:
            return TextSendMessage("目前沒有可投票的食記")
        return _build_vote_flex_from_notebook(notebook)

    return None


def _llm_name_like_restaurant(text: str, user_id: str, actor_line_user_id: str = "") -> bool:
    raw = str(text or "").strip()
    if not raw:
        return False

    cache_key = raw.lower()
    if cache_key in NAME_LIKE_CACHE:
        return bool(NAME_LIKE_CACHE.get(cache_key))

    try:
        ai_manager = HugginManager()
        if actor_line_user_id and ai_manager.is_high_tier_enabled(actor_line_user_id):
            result = ai_manager.analyze_food_dialogue(raw, max_count=1, line_user_id=actor_line_user_id)
            is_like = bool(result.get("name_like"))
            NAME_LIKE_CACHE[cache_key] = is_like
            return is_like
        probe_prompt = (
            "請判斷下列文字是否像餐廳/咖啡廳/飲料店名稱。"
            "只輸出JSON：{\"is_restaurant_name_like\":true/false,\"reason\":\"...\"}。"
            f"\n文字：{raw}"
        )
        rows = ai_manager.extract_restaurant_candidates(probe_prompt, max_count=1, line_user_id=user_id)
        is_like = bool(rows and isinstance(rows[0], dict) and str(rows[0].get("name", "")).strip())
        NAME_LIKE_CACHE[cache_key] = is_like
        return is_like
    except Exception as err:
        print(f"llm name-like classify failed: {err}")
        return False


def _looks_restaurant_related_text(msg: str, user_id: str = "", actor_line_user_id: str = "") -> bool:
    text = str(msg or "").strip()
    if not text:
        return False

    # 短店名特判（例如：小串堂、湘鼎坊）
    if 2 <= len(text) <= 8 and re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9·・\-\s]{2,16}", text):
        shop_like_suffix = ["堂", "坊", "屋", "店", "館", "園", "號", "亭", "軒", "樓", "吧", "居", "麵", "飯", "鍋", "燒", "串", "茶", "咖啡"]
        if any(text.endswith(suf) for suf in shop_like_suffix):
            return True

    if re.search(r"(市|縣).{0,8}(區|鄉|鎮).{0,16}(路|街|巷|段).{0,8}\d+號", text):
        return True

    keywords = ["好吃", "餐廳", "美食", "拉麵", "火鍋", "咖啡", "訂位", "電話", "地址", "店名", "宵夜", "早午餐", "海鮮", "牛排", "燒肉", "居酒屋", "小吃"]
    if any(k in text for k in keywords):
        return True

    # 最後一道：僅非連結短文字，才用 LLM 判斷像不像店名
    if len(text) <= 24 and re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9·・\-\s]{2,24}", text):
        return _llm_name_like_restaurant(text, user_id, actor_line_user_id=actor_line_user_id)

    return False


def _build_pending_text_confirm_flex(sid: str, row: dict):
    return FlexSendMessage(
        alt_text="偵測到可能是餐廳資訊，是否寫入？",
        contents={
            "type": "bubble",
            "styles": {"body": {"backgroundColor": FLEX_COLOR_BG}, "footer": {"backgroundColor": FLEX_COLOR_BG}},
            "body": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {"type": "text", "text": "看起來像餐廳資訊", "weight": "bold", "size": "md", "color": FLEX_COLOR_TEXT},
                    {"type": "text", "text": f"店名：{row.get('店家名稱', '不知道')}", "size": "sm", "wrap": True, "margin": "md", "color": FLEX_COLOR_TEXT},
                    {"type": "text", "text": f"地址：{row.get('店家地址', '不知道')}", "size": "xs", "wrap": True, "color": FLEX_COLOR_SUBTEXT, "margin": "sm"},
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {
                        "type": "button",
                        "style": "primary",
                        "color": FLEX_COLOR_PRIMARY,
                        "height": "sm",
                        "action": {
                            "type": "postback",
                            "label": "寫入食記",
                            "data": f"tg_text|sid={sid}|act=confirm",
                            "displayText": "寫入食記",
                        },
                    },
                    {
                        "type": "button",
                        "style": "primary",
                        "color": FLEX_COLOR_ACCENT,
                        "height": "sm",
                        "margin": "sm",
                        "action": {
                            "type": "postback",
                            "label": "不是餐廳資訊",
                            "data": f"tg_text|sid={sid}|act=skip",
                            "displayText": "不是餐廳資訊",
                        },
                    },
                ],
            },
        },
    )


def _is_recommendation_query(msg: str) -> bool:
    text = str(msg or "").strip()
    if not text:
        return False
    recommend_words = [
        "推薦", "推", "吃什麼", "吃甚麼", "有什麼吃", "有甚麼吃", "吃啥", "吃什麼好", "吃甚麼好",
        "晚餐", "午餐", "早餐", "早午餐", "下午茶", "宵夜", "餐廳", "美食", "好吃的", "可以吃什麼", "可以吃甚麼",
    ]
    return any(w in text for w in recommend_words)


def _is_usage_query(msg: str) -> bool:
    text = str(msg or "").strip()
    if not text:
        return False
    usage_words = ["怎麼用", "如何用", "怎麼玩", "使用方式", "怎麼操作", "help"]
    return any(w in text.lower() for w in usage_words)


def _extract_area_hint(msg: str) -> str:
    text = str(msg or "").strip()
    m = re.search(r"([\u4e00-\u9fff]{2,6})(區|鎮|市)", text)
    if m:
        return f"{m.group(1)}{m.group(2)}"
    m2 = re.match(r"^([\u4e00-\u9fff]{2,6})", text)
    return m2.group(1) if m2 else ""


def _extract_location_hints(text: str, keywords=None):
    content = " ".join([str(text or "").strip()] + [str(k or "").strip() for k in list(keywords or []) if str(k or "").strip()])
    hints = []
    alias_hints = [
        "台北", "新北", "基隆", "桃園", "新竹", "苗栗", "台中", "彰化", "南投", "雲林",
        "嘉義", "台南", "高雄", "屏東", "宜蘭", "花蓮", "台東", "澎湖",
    ]
    for alias in alias_hints:
        if alias in content and alias not in hints:
            hints.append(alias)
    patterns = [
        r"([\u4e00-\u9fff]{2,6}(?:縣|市))",
        r"([\u4e00-\u9fff]{2,6}(?:區|鄉|鎮|市))",
    ]
    for pattern in patterns:
        for match in re.findall(pattern, content):
            hint = str(match or "").strip()
            if hint and hint not in hints:
                hints.append(hint)
    return hints


def _merge_unique_keywords(*parts):
    merged = []
    for part in parts:
        for item in list(part or []):
            value = str(item or "").strip()
            if value and value not in merged:
                merged.append(value)
    return merged


def _build_need_location_reply(query_text: str):
    query = str(query_text or "").strip()
    if query:
        return TextSendMessage(
            f"汪，我先知道你大概想在哪裡吃，才能幫你翻目前食記喔！\n"
            f"像是回我「台北市」「嘉義市東區」這種地點，或直接把 LINE 位置資訊傳給我。"
        )
    return TextSendMessage('汪，先告訴我縣市或區域，或直接把 LINE 位置資訊傳給我，我才能幫你翻當前食記找吃的！')


def _query_local_recommendations(user_id: str, msg: str, limit: int = 3):
    area = _extract_area_hint(msg)
    kw = str(msg or "").strip()
    conn = _get_db_connection()
    rows = []
    try:
        with conn.cursor() as cur:
            if area:
                cur.execute(
                    sql.SQL(
                        """
                        SELECT shop_name, address, gmap_link
                        FROM {}
                        WHERE address ILIKE %s
                           OR shop_name ILIKE %s
                           OR conclusion ILIKE %s
                        ORDER BY RANDOM()
                        LIMIT %s
                        """
                    ).format(sql.Identifier(str(user_id))),
                    (f"%{area}%", f"%{kw[:8]}%", f"%{kw[:8]}%", int(limit)),
                )
                rows = cur.fetchall() or []

            # 區域沒命中時，仍先回自己的食記（避免直接只吐 Google）
            if not rows:
                cur.execute(
                    sql.SQL(
                        """
                        SELECT shop_name, address, gmap_link
                        FROM {}
                        ORDER BY RANDOM()
                        LIMIT %s
                        """
                    ).format(sql.Identifier(str(user_id))),
                    (int(limit),),
                )
                rows = cur.fetchall() or []
    except Exception:
        rows = []
    finally:
        conn.close()

    out = []
    for name, addr, link in rows:
        if _is_unknown_value(name) or _is_unknown_value(addr):
            continue
        out.append({"name": str(name).strip(), "addr": str(addr).strip(), "link": str(link or "").strip()})
    return out


def _query_local_recommendations_strict_area(user_id: str, area: str, limit: int = 3):
    if not area:
        return []
    conn = _get_db_connection()
    rows = []
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    SELECT shop_name, address, gmap_link
                    FROM {}
                    WHERE address ILIKE %s
                    ORDER BY RANDOM()
                    LIMIT %s
                    """
                ).format(sql.Identifier(str(user_id))),
                (f"%{area}%", int(limit)),
            )
            rows = cur.fetchall() or []
    except Exception:
        rows = []
    finally:
        conn.close()

    out = []
    for name, addr, link in rows:
        if _is_unknown_value(name) or _is_unknown_value(addr):
            continue
        out.append({"name": str(name).strip(), "addr": str(addr).strip(), "link": str(link or "").strip()})
    return out


def _query_google_recommendations(msg: str, limit: int = 3):
    api_key = os.getenv("GOOGLE_MAPS_SERVER_API_KEY") or os.getenv("GOOGLE_MAPS_API_KEY") or ""
    if not api_key:
        return []

    query = str(msg or "").strip()
    if "餐廳" not in query and "美食" not in query:
        query = f"{query} 餐廳"

    try:
        resp = requests.get(
            "https://maps.googleapis.com/maps/api/place/textsearch/json",
            params={"query": query, "language": "zh-TW", "region": "tw", "key": api_key},
            timeout=8,
        )
        data = resp.json() if resp.ok else {}
    except Exception:
        return []

    out = []
    for item in (data.get("results") or [])[: max(1, int(limit))]:
        name = str(item.get("name") or "").strip()
        addr = str(item.get("formatted_address") or "").strip()
        place_id = str(item.get("place_id") or "").strip()
        if not name or not addr:
            continue
        link = f"https://www.google.com/maps/place/?q=place_id:{place_id}" if place_id else ""
        out.append({"name": name, "addr": addr, "link": link})
    return out


def _search_current_notebook_restaurants(
    source_type: str,
    user_id: str,
    msg: str,
    keywords=None,
    group_id: str = "",
    group_name: str = "",
    limit: int = 5,
):
    notebook_id = _get_current_notebook_id(source_type, user_id, group_id=group_id, group_name=group_name)
    notebook = _lookup_notebook_by_id(notebook_id) or {}
    table_name = str(notebook.get("source_table_name") or "").strip()
    if not table_name:
        return {"rows": [], "notebook": notebook}

    search_terms = []
    for item in list(keywords or []):
        term = str(item or "").strip()
        if term and term not in search_terms:
            search_terms.append(term)
    for token in re.split(r"[\s,，、/]+", str(msg or "").strip()):
        token = str(token or "").strip()
        if len(token) >= 2 and token not in search_terms:
            search_terms.append(token)
        if len(search_terms) >= 6:
            break

    rows = []
    conn = _get_db_connection()
    try:
        with conn.cursor() as cur:
            for term in search_terms[:6]:
                like_term = f"%{term}%"
                cur.execute(
                    sql.SQL(
                        """
                        SELECT
                            shop_name,
                            address,
                            gmap_link,
                            recomm_dish,
                            conclusion,
                            post_url
                        FROM {}
                        WHERE shop_name ILIKE %s
                           OR address ILIKE %s
                           OR COALESCE(recomm_dish, '') ILIKE %s
                           OR COALESCE(conclusion, '') ILIKE %s
                        ORDER BY
                            CASE WHEN shop_name ILIKE %s THEN 0 ELSE 1 END,
                            CASE WHEN COALESCE(recomm_dish, '') ILIKE %s THEN 0 ELSE 1 END,
                            CASE WHEN COALESCE(conclusion, '') ILIKE %s THEN 0 ELSE 1 END,
                            shop_name ASC
                        LIMIT %s
                        """
                    ).format(sql.Identifier(table_name)),
                    (like_term, like_term, like_term, like_term, like_term, like_term, like_term, int(limit)),
                )
                for shop_name, address, gmap_link, recomm_dish, conclusion, post_url in (cur.fetchall() or []):
                    row = {
                        "name": str(shop_name or "").strip(),
                        "addr": str(address or "").strip(),
                        "link": str(gmap_link or "").strip(),
                        "dish": str(recomm_dish or "").strip(),
                        "comment": str(conclusion or "").strip(),
                        "post_url": str(post_url or "").strip(),
                    }
                    if not row["name"]:
                        continue
                    dedupe_key = (row["name"], row["addr"])
                    if any((existing["name"], existing["addr"]) == dedupe_key for existing in rows):
                        continue
                    rows.append(row)
                    if len(rows) >= limit:
                        return {"rows": rows, "notebook": notebook}
    except Exception as err:
        print(f"search current notebook restaurants failed: {err}")
    finally:
        conn.close()

    return {"rows": rows, "notebook": notebook}


def _build_recommendation_reply(msg: str, user_id: str, source_type: str = "", group_id: str = "", group_name: str = "", search_keywords=None):
    owner_key = _current_notebook_owner_key(source_type, user_id, group_id)
    saved_session = _get_recommendation_session(owner_key) or {}
    current_location_hints = _extract_location_hints(msg, search_keywords)
    saved_location_hints = list(saved_session.get("location_hints") or [])
    active_location_hints = current_location_hints or saved_location_hints
    active_keywords = _merge_unique_keywords(active_location_hints, search_keywords or [])

    if not active_location_hints:
        _save_recommendation_session(
            owner_key,
            {
                "last_query": str(msg or "").strip(),
                "search_keywords": list(search_keywords or []),
                "location_hints": [],
            },
        )
        return _build_need_location_reply(msg)

    _save_recommendation_session(
        owner_key,
        {
            "last_query": str(msg or "").strip(),
            "search_keywords": active_keywords,
            "location_hints": active_location_hints,
        },
    )

    notebook_search = _search_current_notebook_restaurants(
        source_type=source_type,
        user_id=user_id,
        msg=msg,
        keywords=active_keywords,
        group_id=group_id,
        group_name=group_name,
        limit=3,
    )
    notebook_rows = list(notebook_search.get("rows") or [])
    notebook = notebook_search.get("notebook") or {}
    local_rows = notebook_rows[:3]
    google_rows = _query_google_recommendations(" ".join(_merge_unique_keywords(active_location_hints, active_keywords, [msg])), limit=3) if not local_rows else []

    if not local_rows and not google_rows:
        return TextSendMessage("我先找不到適合的推薦，給我更明確的區域或預算，我再幫你挑。")

    body_contents = [
        {"type": "text", "text": "晚餐推薦", "weight": "bold", "size": "md", "color": FLEX_COLOR_TEXT},
        {"type": "text", "text": f"條件：{str(msg).strip()[:30]}", "size": "xs", "color": FLEX_COLOR_SUBTEXT, "margin": "sm", "wrap": True},
    ]

    if local_rows:
        notebook_name = str(notebook.get("notebook_name") or "").strip()
        local_title = f"「{notebook_name}」裡可能有" if notebook_name else "當前食記裡可能有"
        body_contents.append({"type": "text", "text": local_title, "size": "sm", "weight": "bold", "margin": "md", "color": FLEX_COLOR_TEXT})
        for row in local_rows:
            body_contents.append({"type": "text", "text": f"• {row['name']}", "size": "sm", "wrap": True, "margin": "sm", "color": FLEX_COLOR_TEXT})
            body_contents.append({"type": "text", "text": row['addr'], "size": "xs", "color": FLEX_COLOR_SUBTEXT, "wrap": True})
            dish = str(row.get("dish") or "").strip()
            if dish and not _is_unknown_value(dish):
                body_contents.append({"type": "text", "text": f"推薦餐點：{dish}"[:60], "size": "xs", "color": FLEX_COLOR_SUBTEXT, "wrap": True})

    if google_rows:
        body_contents.append({"type": "text", "text": "Google 補充", "size": "sm", "weight": "bold", "margin": "md", "color": FLEX_COLOR_TEXT})
        for row in google_rows:
            body_contents.append({"type": "text", "text": f"• {row['name']}", "size": "sm", "wrap": True, "margin": "sm", "color": FLEX_COLOR_TEXT})
            body_contents.append({"type": "text", "text": row['addr'], "size": "xs", "color": FLEX_COLOR_SUBTEXT, "wrap": True})

    main_link = ""
    for row in local_rows + google_rows:
        if row.get("link") and not _is_unknown_value(row.get("link")):
            main_link = row.get("link")
            break

    footer_contents = []
    if main_link:
        footer_contents.append(
            {
                "type": "button",
                "style": "primary",
                "color": FLEX_COLOR_PRIMARY,
                "height": "sm",
                "action": {"type": "uri", "label": "打開地圖", "uri": main_link},
            }
        )
    if notebook_rows:
        focus = notebook_rows[0]
        direct_query = {
            "notebook_id": str(notebook.get("notebook_id") or ""),
            "focus_title": str(focus.get("name") or ""),
            "focus_address": str(focus.get("addr") or ""),
        }
        if source_type == "group" and group_id:
            direct_query["chat_group_id"] = group_id
        footer_contents.append(
            {
                "type": "button",
                "style": "primary",
                "color": FLEX_COLOR_ACCENT,
                "height": "sm",
                "margin": "sm",
                "action": {"type": "uri", "label": "打開食記", "uri": web_url(f"/u/direct?{urlencode(direct_query)}")},
            }
        )

    return FlexSendMessage(
        alt_text="晚餐推薦",
        contents={
            "type": "bubble",
            "styles": {
                "body": {"backgroundColor": FLEX_COLOR_BG},
                **({"footer": {"backgroundColor": FLEX_COLOR_BG}} if footer_contents else {}),
            },
            "body": {"type": "box", "layout": "vertical", "contents": body_contents},
            **({"footer": {"type": "box", "layout": "vertical", "contents": footer_contents}} if footer_contents else {}),
        },
    )


def _default_high_tier_reply(raw_text: str) -> str:
    text = str(raw_text or "").strip()
    if not text:
        return '汪，貼店名、餐廳介紹、網址，或直接傳位置資訊給我，我比較會幫你整理吃的！'
    if _is_usage_query(text):
        return '汪，想看指令可以直接輸入「貪吃狗！怎麼用？」或 `/?`，找餐廳最推薦直接傳位置資訊給我！'
    if _is_recommendation_query(text):
        return '汪，想找吃的可以直接告訴我區域，或傳位置資訊，我會陪你找附近的好料！'
    return '汪，本狗勾還在聞這句的味道，你可以貼店名、餐廳介紹、網址，或直接傳位置資訊給我！'


def _extract_restaurant_candidates_from_text(raw_text: str, user_id: str, actor_line_user_id: str = ""):
    text = str(raw_text or "").strip()
    if not text:
        return {"candidates": [], "reply": "", "intent": "unknown", "is_high_tier": False, "search_keywords": []}

    ai_manager = HugginManager()
    if actor_line_user_id and ai_manager.is_high_tier_enabled(actor_line_user_id):
        result = ai_manager.analyze_food_dialogue(text, line_user_id=actor_line_user_id)
        if not result.get("is_food_related") and not result.get("name_like") and not result.get("restaurants"):
            return {
                "candidates": [],
                "reply": str(result.get("reply", "")).strip(),
                "intent": str(result.get("intent", "unknown") or "unknown").strip() or "unknown",
                "is_high_tier": True,
                "search_keywords": list(result.get("search_keywords") or []),
            }
        return {
            "candidates": list(result.get("restaurants") or []),
            "reply": str(result.get("reply", "")).strip(),
            "intent": str(result.get("intent", "unknown") or "unknown").strip() or "unknown",
            "is_high_tier": True,
            "search_keywords": list(result.get("search_keywords") or []),
        }

    if not _looks_restaurant_related_text(text, user_id=user_id, actor_line_user_id=actor_line_user_id):
        return {"candidates": [], "reply": "", "intent": "unknown", "is_high_tier": False, "search_keywords": []}

    candidates = ai_manager.extract_restaurant_candidates(text, line_user_id=user_id)

    # 短店名 fallback：抽取器沒抓到時，直接把整句當店名查 Google
    if not candidates and 2 <= len(text) <= 16 and re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9·・\-\s]{2,20}", text):
        candidates = [{"name": text, "address": "", "dishes": "不知道"}]
    return {"candidates": candidates or [], "reply": "", "intent": "restaurant_intro", "is_high_tier": False, "search_keywords": []}


def _try_handle_non_url_restaurant_text(
    msg: str,
    userId: str,
    source_type: str,
    actor_line_user_id: str = "",
    group_id: str = "",
    group_name: str = "",
):
    raw_text = str(msg or "").strip()
    if not raw_text:
        return None

    extraction = _extract_restaurant_candidates_from_text(raw_text, userId, actor_line_user_id=actor_line_user_id)
    candidates = list(extraction.get("candidates") or [])
    assistant_reply = str(extraction.get("reply", "")).strip()
    intent = str(extraction.get("intent", "unknown") or "unknown").strip() or "unknown"
    is_high_tier = bool(extraction.get("is_high_tier"))
    search_keywords = list(extraction.get("search_keywords") or [])
    is_recommendation = intent == "recommendation" or _is_recommendation_query(raw_text)
    if not candidates and is_recommendation:
        recommendation_payload = _build_recommendation_reply(
            raw_text,
            userId,
            source_type=source_type,
            group_id=group_id,
            group_name=group_name,
            search_keywords=search_keywords,
        )
        if isinstance(recommendation_payload, TextSendMessage) and "位置資訊" in str(getattr(recommendation_payload, "text", "")):
            return recommendation_payload
        if assistant_reply:
            return [TextSendMessage(assistant_reply), recommendation_payload]
        return recommendation_payload

    if not candidates:
        if assistant_reply:
            return TextSendMessage(assistant_reply)
        if is_high_tier:
            if _is_usage_query(raw_text):
                return [TextSendMessage('汪，想看完整指令可以輸入「貪吃狗！怎麼用？」或 `/?`。'), _build_hoja_help_flex(source_type=source_type)]
            return TextSendMessage(_default_high_tier_reply(raw_text))
        return None

    first = candidates[0] if isinstance(candidates[0], dict) else {}
    shop_name = str(first.get("name", "")).strip()
    shop_addr = str(first.get("address", "")).strip()
    if _is_unknown_value(shop_name) and _is_unknown_value(shop_addr):
        return None

    geo_manager = GeoManager()
    google_meta = geo_manager.enrich_restaurant_with_google(
        shop_name=shop_name,
        address=shop_addr,
        strategy=_resolve_google_strategy(None),
    )

    final_name = str(google_meta.get("shop_name") or shop_name or "不知道").strip()
    final_addr = str(google_meta.get("google_address") or shop_addr or "不知道").strip()
    if _is_unknown_value(final_name) or _is_unknown_value(final_addr):
        return None

    row = {
        "店家名稱": final_name,
        "店家地址": final_addr,
        "評語": str(msg).strip()[:120] or "文字內容整理",
        "推薦餐點": str(first.get("dishes") or "不知道").strip(),
        "Google星等": google_meta.get("rating", "不知道"),
        "預約方式": google_meta.get("reservation_info", "不知道"),
        "地圖經度": google_meta.get("latitude", "Unknown"),
        "地圖緯度": google_meta.get("longitude", "Unknown"),
        "gmap_link": google_meta.get("gmap_link", "Unknown"),
        "貼文連結": "",
        "貼文作者": "text_input",
    }
    _merge_conclusion_with_google(row, google_meta)
    _attach_google_opening_hours(row, google_meta)
    _attach_detail_fields(row, google_meta)

    current_notebook_id = _get_current_notebook_id(
        source_type=source_type,
        user_id=userId,
        group_id=group_id,
        group_name=group_name,
    )
    write_context = {
        "actor_line_user_id": str(actor_line_user_id or userId).strip(),
        "chat_type": str(source_type or "user").strip(),
        "chat_group_id": str(group_id or "").strip(),
        "chat_name": str(group_name or "").strip(),
        "notebook_id": str(current_notebook_id or "").strip(),
        "source_table_name": str(userId or "").strip(),
    }
    threading.Thread(
        target=handle_database_operations,
        args=(userId, row, write_context, "text_input", row.get("gmap_link", "")),
    ).start()
    detail_url = _build_restaurant_detail_url(
        actor_line_user_id if source_type == "group" else userId,
        row.get("location_id", ""),
        notebook_id=current_notebook_id,
        chat_context=source_type if source_type == "group" else "",
        chat_group_id=group_id if source_type == "group" else "",
    ) or _build_food_journal_url(row, notebook_id=current_notebook_id)
    payloads = _build_restaurant_success_message(
        {
            "restaurant_data": row,
            "gmap_link": row.get("gmap_link", ""),
            "reservation_info": row.get("預約方式", ""),
        },
        food_journal_url=detail_url,
        line_user_id=userId,
        notebook_name=_notebook_display_name(current_notebook_id),
    )
    super_bad_reply = _build_super_bad_reply(row)
    if super_bad_reply:
        payloads.append(super_bad_reply)
    return payloads[0] if len(payloads) == 1 else payloads


def _is_group_command_open(text: str) -> bool:
    command = _parse_hoja_command(text)
    return bool(command and command.get("action") == HOJA_ACTION_ACTIVATE)


def _is_group_command_close(text: str) -> bool:
    command = _parse_hoja_command(text)
    return bool(command and command.get("action") == HOJA_ACTION_MUTE)


def _is_google_maps_url(url):
    try:
        parsed = urlparse(str(url or ""))
        if parsed.scheme.lower() not in {"http", "https"}:
            return False
        host = (parsed.hostname or "").lower().removeprefix("www.")
        path = parsed.path.lower()
        if host in {"maps.app.goo.gl", "g.page"}:
            return True
        if host.startswith("maps.") and host[5:] in GOOGLE_DOMAINS:
            return True
        if host in GOOGLE_DOMAINS or host == "goo.gl":
            return path == "/maps" or path.startswith("/maps/")
    except ValueError:
        pass
    return False


# Function to check if the message is a URL and categorize it
def categorize_url(
    msg,
    userId,
    google_strategy=None,
    quota_line_user_id="",
    original_post_name: str = "",
    source_type: str = "",
    group_id: str = "",
    group_name: str = "",
    actor_line_user_id: str = "",
):

    log_context = _build_event_log_context(
        user_id=userId,
        source_type=source_type,
        group_id=group_id,
        group_name=group_name,
        actor_line_user_id=actor_line_user_id,
    )

    target_url = _extract_first_url(msg)

    # Check if msg contains URL
    if target_url:
        # Categorizing based on the domain
        lower_msg = target_url.lower()

        if _is_google_maps_url(target_url):
            return _handle_social_post(
                target_url,
                userId,
                PostManager.getGmapPost,
                "Google Maps",
                google_strategy=google_strategy,
                quota_line_user_id=quota_line_user_id,
                log_context=log_context,
                maps_parse_only=_should_block_for_daily_quota(quota_line_user_id, DAILY_QUOTA_USAGE_LINK),
            )

        if "instagram.com/stories/" in lower_msg:
            return _handle_ig_story_post(
                target_url,
                userId,
                google_strategy=google_strategy,
                quota_line_user_id=quota_line_user_id,
                log_context=log_context,
            )

        if "instagram.com" in lower_msg:
            return _handle_social_post(
                target_url,
                userId,
                PostManager.getIgPost,
                "IG",
                google_strategy=google_strategy,
                quota_line_user_id=quota_line_user_id,
                log_context=log_context,
            )
        if "facebook.com" in lower_msg or "fb.watch" in lower_msg:
            return _handle_social_post(
                target_url,
                userId,
                PostManager.getFbPost,
                "FB",
                google_strategy=google_strategy,
                quota_line_user_id=quota_line_user_id,
                log_context=log_context,
            )
        if "tiktok.com" in lower_msg:
            return _handle_social_post(
                target_url,
                userId,
                PostManager.getTkPost,
                "TikTok",
                google_strategy=google_strategy,
                quota_line_user_id=quota_line_user_id,
                log_context=log_context,
            )
        if "xiaohongshu.com" in lower_msg or "xhslink.com" in lower_msg:
            return _handle_social_post(
                target_url,
                userId,
                PostManager.getRbPost,
                "小紅書",
                google_strategy=google_strategy,
                quota_line_user_id=quota_line_user_id,
                log_context=log_context,
            )
        if (
            ("youtube.com/watch" in lower_msg)
            or ("youtube.com/shorts/" in lower_msg)
            or ("youtu.be/" in lower_msg)
        ):
            return _handle_social_post(
                target_url,
                userId,
                PostManager.getYtPost,
                "YouTube",
                google_strategy=google_strategy,
                quota_line_user_id=quota_line_user_id,
                log_context=log_context,
            )
        else:
            return _handle_social_post(
                target_url,
                userId,
                PostManager.getGenericPost,
                "網站文章",
                google_strategy=google_strategy,
                quota_line_user_id=quota_line_user_id,
                log_context=log_context,
            )
    else:
        return {"text": "你的狗勾等級還不支援\"隨便聊聊\"，請貼上含網址的內容試試看!"}


URL_JOB_NO_DATA_MESSAGE = (
    "這次沒有取得可用的餐廳資料。"
    "請確認連結可公開瀏覽，或直接貼上貼文內文、店名與地址。"
)


def _place_classification_requires_confirmation(row):
    """Use the shared provider mapping rather than Recorder-only heuristics."""
    row = row if isinstance(row, dict) else {}
    explicit = str(row.get("place_type") or row.get("地點類型") or "").strip().lower()
    try:
        return PlaceType(explicit) is PlaceType.UNKNOWN
    except ValueError:
        pass
    classification = classify_provider_types(
        str(row.get("primary_type") or row.get("primaryType") or ""),
        row.get("types") or row.get("google_types") or [],
    )
    return classification.requires_confirmation


def _reserve_daily_link_quota(line_user_id):
    """Revalidate and charge a limited user's successful link processing once."""
    if not _is_daily_quota_limited_user(line_user_id):
        return True, False
    if _should_block_for_daily_quota(line_user_id, DAILY_QUOTA_USAGE_LINK):
        return False, False
    _increment_daily_quota_usage(line_user_id, DAILY_QUOTA_USAGE_LINK)
    return True, True


def _finalize_pending_place_import(reply):
    """Persist a high-confidence result or retain low-confidence context for LINE.

    The parser only builds previews. This helper is consumed exclusively by
    explicit save actions; an unknown type requires a second user choice.
    """
    pending = reply.get("_pending_place_import") if isinstance(reply, dict) else None
    if not isinstance(pending, dict):
        return None
    row = pending.get("row") if isinstance(pending.get("row"), dict) else {}
    if not row:
        raise ValueError("pending place import has no place payload")

    if _place_classification_requires_confirmation(row):
        _cleanup_expired_place_type_confirmation_memory()
        _purge_expired_place_type_confirmation_states()
        sid = uuid.uuid4().hex[:12]
        state = dict(pending)
        state["row"] = row
        state["created_at"] = time.time()
        state["pending_kind"] = "place_type_confirmation"
        state["expires_at"] = state["created_at"] + PLACE_TYPE_CONFIRMATION_TTL_SECONDS
        PENDING_TEXT_STATE[sid] = state
        _save_pending_text_state(sid, state)
        reply["type_confirmation_sid"] = sid
        place_name = str(row.get("店家名稱") or "").strip()
        subject = f"「{place_name}」" if place_name and not _is_unknown_value(place_name) else "這個地點"
        return build_place_type_confirmation(
            f"我還不能確定{subject}的類型，請選擇餐廳、景點或飯店後再儲存。",
            f"tg_type|sid={sid}",
        )

    result = handle_database_operations(
        str(pending.get("user_id") or "").strip(),
        row,
        pending.get("log_context") or {},
        str(pending.get("platform") or ""),
        str(pending.get("source_url") or row.get("貼文連結") or row.get("gmap_link") or ""),
        source_place_key=str(pending.get("source_place_key") or ""),
    )
    reply["import_result"] = result
    return None


def _url_job_text_or_fallback(value):
    text = str(value or "").strip()
    return text or URL_JOB_NO_DATA_MESSAGE


def _url_job_failure_message(err):
    if isinstance(err, TimeoutError) or "timeout" in str(err or "").lower() or "逾時" in str(err or ""):
        return "這次外部服務處理逾時，貪吃狗已停止等待，請稍後再試一次。"
    return "這次連結處理失敗，貪吃狗已記錄問題，請稍後再試一次。"


def _run_url_message_job(
    line_bot_api,
    push_target,
    msg,
    user_id,
    quota_line_user_id="",
    source_type="",
    group_id="",
    group_name="",
    actor_line_user_id="",
    delivery=None,
):
    reply = None
    try:
        reply = categorize_url(
            msg,
            user_id,
            quota_line_user_id=quota_line_user_id,
            source_type=source_type,
            group_id=group_id,
            group_name=group_name,
            actor_line_user_id=actor_line_user_id,
        )
        print(f"async url job result: {reply}")

        if isinstance(reply, dict) and source_type == "group" and reply.get("silent_group"):
            return

        reply = _stage_link_preview(
            reply, user_id=user_id, source_url=msg, quota_line_user_id=quota_line_user_id,
            source_type=source_type, group_id=group_id, actor_line_user_id=actor_line_user_id,
        )

        if isinstance(reply, dict) and reply.get("place_carousel_sid"):
            sid = str(reply.get("place_carousel_sid"))
            state = MULTI_SELECT_STATE.get(sid) or _get_multi_select_state(sid)
            message = _build_place_carousel_flex(state) if state else TextSendMessage(PLACE_CAROUSEL_EXPIRED_REPLY)
        elif isinstance(reply, dict) and reply.get("multi_select_sid"):
            sid = str(reply.get("multi_select_sid"))
            state = MULTI_SELECT_STATE.get(sid) or _get_multi_select_state(sid)
            message = _build_multi_select_flex(state) if state else TextSendMessage("多選清單已過期，請重貼一次連結。")
        elif isinstance(reply, dict):
            detail_url = ""
            notebook_name = ""
            link = reply.get("gmap_link")
            if link and not _is_unknown_value(link):
                current_notebook_id = _get_current_notebook_id(
                    source_type=source_type,
                    user_id=user_id,
                    group_id=group_id,
                    group_name=group_name,
                )
                detail_url = _build_restaurant_detail_url(
                    actor_line_user_id if source_type == "group" else user_id,
                    reply.get("location_id", ""),
                    notebook_id=current_notebook_id,
                    chat_context=source_type if source_type == "group" else "",
                    chat_group_id=group_id if source_type == "group" else "",
                ) or _build_food_journal_url(reply, notebook_id=current_notebook_id)
                notebook_name = _notebook_display_name(current_notebook_id)

            if _reply_has_place_data(reply):
                payloads = _build_restaurant_success_message(
                    reply,
                    food_journal_url=detail_url,
                    line_user_id=user_id,
                    notebook_name=notebook_name,
                )
            else:
                payloads = [TextSendMessage(_url_job_text_or_fallback(reply.get("text")))]

            super_bad_reply = _build_super_bad_reply(reply)
            if super_bad_reply:
                payloads.append(super_bad_reply)
            message = payloads[0] if len(payloads) == 1 else payloads
        else:
            message = TextSendMessage(_url_job_text_or_fallback(reply))

        if delivery is not None:
            delivery.send(message)
        else:
            _push_primary_and_optional_messages(line_bot_api, push_target, message)

        if isinstance(reply, dict) and reply.get("super_bad_pending"):
            threading.Thread(
                target=_push_async_super_bad_warning,
                args=(line_bot_api, push_target, reply, reply.get("google_strategy")),
                daemon=True,
            ).start()
        if isinstance(reply, dict) and reply.get("location_id") and not reply.get("place_carousel_sid"):
            threading.Thread(
                target=_prefetch_parking_cache_for_reply,
                args=(user_id, reply),
                daemon=True,
            ).start()
    except Exception as err:
        traceback.print_exc()
        print(f"async url job failed: {err}")
        try:
            if delivery is not None:
                delivery.send(TextSendMessage(_url_job_failure_message(err)))
            else:
                line_bot_api.push_message(push_target, TextSendMessage(_url_job_failure_message(err)))
        except Exception:
            traceback.print_exc()


def _push_primary_and_optional_messages(line_bot_api, push_target, message):
    messages = list(message) if isinstance(message, (list, tuple)) else [message]
    messages = [item for item in messages if item is not None]
    if not messages:
        return
    line_bot_api.push_message(push_target, messages[0])
    for optional in messages[1:]:
        try:
            line_bot_api.push_message(push_target, optional)
        except Exception as err:
            print(f"optional LINE message failed: {type(err).__name__}: {err}")


def _run_url_batch_job(
    line_bot_api, push_target, urls, user_id, quota_line_user_id="",
    source_type="", group_id="", group_name="", actor_line_user_id="",
):
    """Parse every accepted link, then push one bounded, saveable carousel."""
    if len(urls) > URL_MESSAGE_MAX_LINKS:
        line_bot_api.push_message(push_target, TextSendMessage(URL_MESSAGE_LIMIT_REPLY))
        return
    try:
        context = _build_event_log_context(
            user_id=user_id, source_type=source_type, group_id=group_id,
            group_name=group_name, actor_line_user_id=actor_line_user_id,
        )
        context["notebook_id"] = _get_current_notebook_id(
            source_type=source_type, user_id=user_id, group_id=group_id, group_name=group_name)
        rows, notices = [], []
        total_rows = 0
        for number, url in enumerate(dict.fromkeys(urls), 1):
            try:
                if not _is_google_maps_url(url) and _should_block_for_daily_quota(quota_line_user_id, DAILY_QUOTA_USAGE_LINK):
                    notices.append(f"第 {number} 個連結：{DAILY_NLP_LIMIT_EXCEEDED_REPLY}")
                    continue
                reply = categorize_url(
                    url, user_id, quota_line_user_id=quota_line_user_id,
                    source_type=source_type, group_id=group_id, group_name=group_name,
                    actor_line_user_id=actor_line_user_id,
                )
                if isinstance(reply, dict) and source_type == "group" and reply.get("silent_group"):
                    continue
                reply = _stage_link_preview(
                    reply, user_id=user_id, source_url=url, quota_line_user_id=quota_line_user_id,
                    source_type=source_type, group_id=group_id, actor_line_user_id=actor_line_user_id,
                )
                sid = reply.get("place_carousel_sid") if isinstance(reply, dict) else None
                preview = (MULTI_SELECT_STATE.get(sid) or _get_multi_select_state(sid)) if sid else None
                if not preview or not preview.get("rows"):
                    notices.append(f"第 {number} 個連結：這次沒有取得可用的地點資料，請單獨重傳。")
                    continue
                for original in preview["rows"]:
                    total_rows += 1
                    if len(rows) >= URL_BATCH_MAX_PLACES:
                        continue
                    row = dict(original)
                    row["_batch_source_url"] = url
                    row["_batch_platform"] = preview.get("platform") or "link"
                    row["_batch_quota_exempt"] = bool(preview.get("quota_exempt"))
                    row["貼文連結"] = row.get("貼文連結") or url
                    rows.append(row)
            except Exception as err:
                traceback.print_exc()
                notices.append(f"第 {number} 個連結：{_url_job_failure_message(err)}")
        messages = []
        if rows:
            _cleanup_multi_select_state()
            sid = uuid.uuid4().hex[:16]
            state = {
                "kind": PLACE_CAROUSEL_KIND, "session_id": sid, "created_at": time.time(),
                "user_id": user_id, "msg": "", "platform": "batch", "batch_links": True,
                "quota_line_user_id": quota_line_user_id, "log_context": context,
                "rows": rows, "saved": {}, "notebook_name": _safe_notebook_name(context["notebook_id"]),
            }
            _save_multi_select_state(sid, state)
            MULTI_SELECT_STATE[sid] = state
            messages.append(_build_place_carousel_flex(state))
        if total_rows > len(rows):
            notices.append(
                f"汪～這批最多顯示 {URL_BATCH_MAX_PLACES} 張地點卡 🐾 "
                f"還有 {total_rows - len(rows)} 個地點沒放進來，想看完整結果請分批傳送原始連結。")
        if notices:
            messages.append(TextSendMessage("\n".join(notices),
                quick_reply=messages[0].quick_reply if messages else None))
        _push_primary_and_optional_messages(line_bot_api, push_target, messages)
    except Exception as err:
        traceback.print_exc()
        line_bot_api.push_message(push_target, TextSendMessage(_url_job_failure_message(err)))


def _dispatch_url_batch_async(line_bot_api, push_target, urls, user_id, **context):
    threading.Thread(
        target=_run_url_batch_job, args=(line_bot_api, push_target, list(urls), user_id),
        kwargs=context, daemon=True,
    ).start()


def _show_url_loading(user_id):
    try:
        response = requests.post(
            'https://api.line.me/v2/bot/chat/loading/start',
            headers={'Authorization': f'Bearer {LINE_CHANNEL_ACCESS_TOKEN}'},
            json={'chatId': user_id, 'loadingSeconds': 60},
            timeout=2,
        )
        if response.status_code != 202 and response.status_code != 200:
            print(f'url_loading rejected: {response.status_code}')
    except Exception:
        print('url_loading unavailable')


def _dispatch_url_message_async(
    line_bot_api,
    push_target,
    msg,
    user_id,
    quota_line_user_id="",
    source_type="",
    group_id="",
    group_name="",
    actor_line_user_id="",
    delivery=None,
):
    threading.Thread(
        target=_run_url_message_job,
        args=(line_bot_api, push_target, msg, user_id),
        kwargs={
            "quota_line_user_id": quota_line_user_id,
            "source_type": source_type,
            "group_id": group_id,
            "group_name": group_name,
            "actor_line_user_id": actor_line_user_id,
            "delivery": delivery,
        },
        daemon=True,
    ).start()


IMAGE_OCR_ACK_REPLY = "收到圖片！貪吃狗正在讀圖片裡的店名、地址和菜單，稍等一下🐶"
IMAGE_OCR_UNAVAILABLE_REPLY = "這張圖片暫時讀不出來，請稍後再試，或直接傳店名加地址給我。"
IMAGE_OCR_EMPTY_REPLY = "這張圖片裡找不到可以辨識的文字，可以換一張有店名或招牌的圖片，或直接傳店名加地址。"
IMAGE_OCR_NO_PLACE_REPLY = "我讀到圖片裡的文字了，但找不到明確的店家資訊：\n{text}\n\n可以補上店名或地址再傳一次。"
IMAGE_OCR_PREVIEW_CHARS = 300


def _download_line_image(line_bot_api, message_id):
    content = line_bot_api.get_message_content(message_id)
    raw = getattr(content, "content", None)
    if raw is None:
        raw = b"".join(content.iter_content())
    return bytes(raw or b"")


def _run_image_message_job(
    line_bot_api,
    push_target,
    message_id,
    user_id,
    quota_line_user_id="",
    source_type="",
    group_id="",
    group_name="",
    actor_line_user_id="",
):
    """OCR a LINE image, then reuse the plain-text restaurant flow on the transcript."""
    log_context = _build_event_log_context(
        user_id=user_id, source_type=source_type, group_id=group_id,
        group_name=group_name, actor_line_user_id=actor_line_user_id,
    )
    try:
        ocr = read_image_text(_download_line_image(line_bot_api, message_id))
        status = str(ocr.get("status") or "")
        text = str(ocr.get("text") or "").strip()
        _log_hoja_event(
            event_type="image_ocr_result",
            status=status,
            message=text[:200],
            platform="LINE image",
            context=log_context,
            detail={"engine": ocr.get("engine", ""), "digest": ocr.get("digest", ""), "chars": len(text)},
        )
        if status in {"unavailable", "invalid"}:
            line_bot_api.push_message(push_target, TextSendMessage(IMAGE_OCR_UNAVAILABLE_REPLY))
            return
        if not text:
            line_bot_api.push_message(push_target, TextSendMessage(IMAGE_OCR_EMPTY_REPLY))
            return
        if _is_daily_quota_limited_user(quota_line_user_id):
            _increment_daily_quota_usage(quota_line_user_id, DAILY_QUOTA_USAGE_TEXT)
        reply = _try_handle_non_url_restaurant_text(
            text,
            user_id,
            source_type,
            actor_line_user_id=actor_line_user_id,
            group_id=group_id,
            group_name=group_name,
        )
        if not reply:
            preview = text[:IMAGE_OCR_PREVIEW_CHARS] + ("…" if len(text) > IMAGE_OCR_PREVIEW_CHARS else "")
            reply = TextSendMessage(IMAGE_OCR_NO_PLACE_REPLY.format(text=preview))
        _push_primary_and_optional_messages(line_bot_api, push_target, reply)
    except Exception as err:
        traceback.print_exc()
        print(f"image ocr job failed: {err}")
        try:
            line_bot_api.push_message(push_target, TextSendMessage(_url_job_failure_message(err)))
        except Exception:
            traceback.print_exc()


def _dispatch_image_message_async(
    line_bot_api,
    push_target,
    message_id,
    user_id,
    quota_line_user_id="",
    source_type="",
    group_id="",
    group_name="",
    actor_line_user_id="",
):
    threading.Thread(
        target=_run_image_message_job,
        args=(line_bot_api, push_target, message_id, user_id),
        kwargs={
            "quota_line_user_id": quota_line_user_id,
            "source_type": source_type,
            "group_id": group_id,
            "group_name": group_name,
            "actor_line_user_id": actor_line_user_id,
        },
        daemon=True,
    ).start()


app = Flask(__name__)

# Accept both "/" and "/callback" so LINE webhook can use either path.
@app.route("/", methods=['POST'])
@app.route("/callback", methods=['POST'])
def linebot():
    body = request.get_data(as_text=True)
    if not LINE_CHANNEL_ACCESS_TOKEN or not LINE_CHANNEL_SECRET:
        return "Missing LINE channel configuration", 500
    try:
        WebhookHandler(LINE_CHANNEL_SECRET).handle(body, request.headers.get('X-Line-Signature', ''))
    except InvalidSignatureError:
        return 'Invalid signature', 400
    try:
        events = json.loads(body).get('events') or []
    except (ValueError, AttributeError):
        return 'Invalid webhook', 400
    for event in events:
        _handle_line_event(event)
    return 'OK'


def _handle_line_event(inbound_event):
    received_at = time.monotonic()
    body = json.dumps({'events': [inbound_event]})
    line_bot_api = None
    underlying_line_bot_api = None
    audit_context = {}
    tk = ""
    reply = None
    try:
        json_data = {'events': [inbound_event]}
        underlying_line_bot_api = LineBotApi(LINE_CHANNEL_ACCESS_TOKEN)
        events = [inbound_event]
        record_inbound_event(build_audit_context(inbound_event), inbound_event)
        event = events[0]
        audit_context = build_audit_context(event)
        line_bot_api = AuditedLineBotApi(underlying_line_bot_api, audit_context)
        tk = event.get('replyToken', '')
        event_type = event.get('type', '')
        source = event.get('source', {})
        source_type = source.get('type', '')
        actor_line_user_id = source.get('userId', '') if source_type in {'group', 'user', 'room'} else ''

        group_id = source.get('groupId', '') if source_type == 'group' else ''
        group_name = _get_group_name(line_bot_api, group_id) if source_type == 'group' else ""
        if source_type == 'group':
            userId = _upsert_group_notebook(group_id, group_name=group_name)
            conn = _get_db_connection()
            try:
                observe_group_member(conn, group_id, actor_line_user_id)
                conn.commit()
            finally:
                conn.close()
        elif source_type == 'user':
            userId = source.get('userId', '')
        else:
            userId = source.get('userId', '') or source.get('roomId', '') or 'unknown_user'
        quota_line_user_id = _get_quota_subject_user_id(actor_line_user_id, userId)

        print("source_type:" + source_type)
        print("event_type:" + event_type)
        print(sanitize_payload(json_data))

        if event_type == 'follow' and source_type == 'user':
            userId = source.get('userId', '')
            if userId:
                # 在用戶重新關注時，確保其當前食記狀態被正確檢索或初始化
                # 這會觸發 _get_current_notebook_id 檢查 hoja_current_notebooks
                # 並在需要時設定或恢復其當前食記
                _get_current_notebook_id(source_type='user', user_id=userId)

            if tk:
                line_bot_api.reply_message(tk, _build_hoja_onboarding_flex(source_type='user'))
            return 'OK'

        if event_type == 'memberJoined' and source_type == 'group' and group_id:
            notebook_id = _get_current_notebook_id('group', userId, group_id=group_id, group_name=group_name)
            joined_ids = [m.get('userId') for m in event.get('joined', {}).get('members', []) if m.get('type') == 'user' and m.get('userId')]
            _sync_group_notebook_members(group_id, notebook_id, 'member_joined', api=line_bot_api, joined_ids=joined_ids)
            return 'OK'

        if event_type == 'memberLeft' and source_type == 'group' and group_id:
            conn = _get_db_connection()
            try:
                for member in event.get('left', {}).get('members', []):
                    observe_group_member(conn, group_id, member.get('userId'), active=False)
                conn.commit()
            finally:
                conn.close()
            return 'OK'

        # 群組被加入時，先建立群組專用食記 table 與 registry
        if event_type == 'join' and source_type == 'group' and group_id:
            notebook_id = _get_current_notebook_id('group', userId, group_id=group_id, group_name=group_name)
            _sync_group_notebook_members(group_id, notebook_id, 'bot_join', api=line_bot_api)
            _set_group_reply_enabled(group_id, True)
            dbm = DatabaseManager(userId)
            try:
                dbm.check_and_create_table()
            finally:
                dbm.close()
            if tk:
                line_bot_api.reply_message(
                    tk,
                    [
                        TextSendMessage("Hoja已加入群組，已建立本群專用食記。"),
                        _build_hoja_onboarding_flex(source_type='group'),
                    ],
                )
            return 'OK'

        # 處理多選 Flex postback
        if event_type == 'postback':
            postback_data = str(event.get('postback', {}).get('data', '')).strip()
            if postback_data.startswith('hoja_notebook|'):
                parts = postback_data.split('|')[1:]
                kv = {}
                for part in parts:
                    if '=' in part:
                        k, v = part.split('=', 1)
                        kv[k] = v

                if kv.get('act') == 'switch':
                    target_notebook_id = str(kv.get('notebook_id') or '').strip()
                    notebook = _lookup_notebook_by_id(target_notebook_id)
                    if not notebook:
                        line_bot_api.reply_message(tk, TextSendMessage('找不到這本食記，請重新開啟選單。'))
                        return 'OK'

                    if source_type == 'group':
                        if notebook.get('notebook_type') != 'group' or notebook.get('owner_group_id') != group_id:
                            line_bot_api.reply_message(tk, TextSendMessage('群組只能切換本群的群組食記。'))
                            return 'OK'

                    conn = _get_db_connection()
                    try:
                        require_access(conn, actor_line_user_id or userId, target_notebook_id,
                                       trusted_group_id=group_id if source_type == 'group' else '')
                    finally:
                        conn.close()
                    if source_type == 'group':
                        _sync_group_notebook_members(group_id, target_notebook_id, 'group_notebook_set', api=line_bot_api)
                    _set_current_notebook(_current_notebook_owner_key(source_type, userId, group_id), target_notebook_id)
                    line_bot_api.reply_message(
                        tk,
                        TextSendMessage(f"已切換當前食記：{str(notebook.get('notebook_name') or target_notebook_id)}"),
                    )
                    return 'OK'

            if postback_data.startswith('tg_select|'):
                parts = postback_data.split('|')[1:]
                kv = {}
                for part in parts:
                    if '=' in part:
                        k, v = part.split('=', 1)
                        kv[k] = v
                sid = kv.get('sid', '')
                act = kv.get('act', '')

                # 多 worker 下記憶體快取可能是舊資料，必須以 DB 最新狀態為準
                state = _get_multi_select_state(sid)
                if not state:
                    state = MULTI_SELECT_STATE.get(sid)
                if state:
                    MULTI_SELECT_STATE[sid] = state
                if not state:
                    line_bot_api.reply_message(tk, TextSendMessage('這份多選清單已過期，請重新貼一次連結。'))
                    return 'OK'

                state_context = state.get('log_context') or {}
                if str(state.get('user_id') or '') != str(userId):
                    raise PermissionError('Notebook access denied')
                if state_context.get('notebook_id'):
                    conn = _get_db_connection()
                    try:
                        require_access(conn, actor_line_user_id or userId, state_context['notebook_id'],
                                       trusted_group_id=group_id if source_type == 'group' else '')
                    finally:
                        conn.close()
                selected = set(state.get('selected_indexes', []))
                names = state.get('names', [])
                if act == 'toggle':
                    try:
                        idx = int(kv.get('idx', '-1'))
                    except ValueError:
                        idx = -1
                    if 0 <= idx < len(names):
                        if idx in selected:
                            selected.remove(idx)
                        else:
                            selected.add(idx)
                        if not selected:
                            selected = {idx}
                        state['selected_indexes'] = sorted(selected)
                        _save_multi_select_state(sid, state)
                    line_bot_api.reply_message(tk, _build_multi_select_flex(state))
                    return 'OK'

                if act == 'all':
                    state['selected_indexes'] = list(range(len(names)))
                    _save_multi_select_state(sid, state)
                    line_bot_api.reply_message(tk, _build_multi_select_flex(state))
                    return 'OK'

                if act == 'none':
                    state['selected_indexes'] = []
                    _save_multi_select_state(sid, state)
                    line_bot_api.reply_message(tk, _build_multi_select_flex(state))
                    return 'OK'

                if act == 'submit':
                    selected_entries = []
                    for idx in sorted(selected):
                        if 0 <= idx < len(state.get('candidates', [])):
                            selected_entries.append(state['candidates'][idx])
                    if not selected_entries:
                        line_bot_api.reply_message(tk, TextSendMessage('至少要選一家店喔。'))
                        return 'OK'

                    write_context = state.get('log_context') or {
                        "actor_line_user_id": str(actor_line_user_id or userId).strip(),
                        "chat_type": str(source_type or "user").strip(),
                        "chat_group_id": str(group_id or "").strip(),
                        "chat_name": str(group_name or "").strip(),
                        "notebook_id": _get_current_notebook_id(
                            source_type=source_type,
                            user_id=state.get('user_id') or userId,
                            group_id=group_id,
                            group_name=group_name,
                        ),
                        "source_table_name": str(state.get('user_id') or userId).strip(),
                    }

                    write_context = dict(write_context)
                    write_context['actor_line_user_id'] = str(actor_line_user_id or userId)
                    write_context['chat_type'] = source_type
                    write_context['chat_group_id'] = group_id
                    # 逐家寫入並回覆摘要
                    summaries = []
                    for entry in selected_entries:
                        shop_name = str(entry.get('name', '')).strip()
                        shop_addr = str(entry.get('address', '')).strip()
                        if _is_unknown_value(shop_name) and _is_unknown_value(shop_addr):
                            continue
                        geo_manager = GeoManager()
                        strategy = _resolve_google_strategy(state.get('google_strategy'))
                        google_meta = geo_manager.enrich_restaurant_with_google(shop_name=shop_name, address=shop_addr, strategy=strategy)
                        final_name = str(google_meta.get('shop_name') or shop_name or '不知道').strip()
                        final_addr = str(google_meta.get('google_address') or shop_addr or '不知道').strip()
                        if _is_unknown_value(final_name) or _is_unknown_value(final_addr):
                            continue

                        row = {
                            '店家名稱': final_name,
                            '店家地址': final_addr,
                            '評語': str(entry.get('comment') or '文章整理').strip(),
                            '推薦餐點': str(entry.get('dishes') or '不知道').strip(),
                            'Google星等': google_meta.get('rating', '不知道'),
                            '預約方式': google_meta.get('reservation_info', '不知道'),
                            '地圖經度': google_meta.get('latitude', 'Unknown'),
                            '地圖緯度': google_meta.get('longitude', 'Unknown'),
                            'gmap_link': google_meta.get('gmap_link', 'Unknown'),
                            '貼文連結': state.get('msg', ''),
                            '貼文作者': state.get('author', 'unknown_user'),
                        }
                        _merge_conclusion_with_google(row, google_meta)
                        _attach_google_opening_hours(row, google_meta)
                        _attach_detail_fields(row, google_meta)
                        threading.Thread(
                            target=handle_database_operations,
                            args=(
                                state.get('user_id'),
                                row,
                                write_context,
                                "multi_select",
                                state.get('msg', ''),
                            ),
                        ).start()
                        summaries.append(f"- {final_name}")

                    MULTI_SELECT_STATE.pop(sid, None)
                    _delete_multi_select_state(sid)
                    if not summaries:
                        line_bot_api.reply_message(tk, TextSendMessage('這篇內容有抓到多家餐廳，但地址資訊不足，這次先不寫入。'))
                    else:
                        if _is_daily_quota_limited_user(state.get('quota_line_user_id', '')):
                            _increment_daily_quota_usage(state.get('quota_line_user_id', ''), DAILY_QUOTA_USAGE_LINK)
                        line_bot_api.reply_message(tk, TextSendMessage('已處理並寫入食記：\n' + '\n'.join(summaries)))
                    return 'OK'

            if postback_data.startswith('tg_text|'):
                parts = postback_data.split('|')[1:]
                kv = {}
                for part in parts:
                    if '=' in part:
                        k, v = part.split('=', 1)
                        kv[k] = v
                sid = kv.get('sid', '')
                act = kv.get('act', '')
                state = _get_pending_text_state(sid) or PENDING_TEXT_STATE.get(sid)
                if not state:
                    line_bot_api.reply_message(tk, TextSendMessage('這筆待確認資料已過期。'))
                    return 'OK'

                callback_context = {
                    "user_id": str(userId),
                    "actor_line_user_id": str(actor_line_user_id or userId),
                    "chat_type": source_type,
                    "chat_group_id": group_id,
                }
                if (not state.get('user_id') or str(state['user_id']) != str(userId)
                        or state.get('pending_kind') == 'place_type_confirmation'
                        or not _confirmation_context_matches(state, callback_context)):
                    raise PermissionError('Notebook access denied')
                saved_context = state.get('log_context') or {}
                if saved_context.get('notebook_id'):
                    conn = _get_db_connection()
                    try:
                        require_access(conn, actor_line_user_id or userId, saved_context['notebook_id'],
                                       trusted_group_id=group_id if source_type == 'group' else '')
                    finally:
                        conn.close()

                if act == 'confirm':
                    row = state.get('row') or {}
                    target_user = state.get('user_id') or userId
                    write_context = state.get('log_context') or {
                        "actor_line_user_id": str(actor_line_user_id or target_user).strip(),
                        "chat_type": str(source_type or "user").strip(),
                        "chat_group_id": str(group_id or "").strip(),
                        "chat_name": str(group_name or "").strip(),
                        "notebook_id": _get_current_notebook_id(
                            source_type=source_type,
                            user_id=target_user,
                            group_id=group_id,
                            group_name=group_name,
                        ),
                        "source_table_name": str(target_user).strip(),
                    }
                    write_context = dict(write_context)
                    write_context['actor_line_user_id'] = str(actor_line_user_id or userId)
                    write_context['chat_type'] = source_type
                    write_context['chat_group_id'] = group_id
                    threading.Thread(
                        target=handle_database_operations,
                        args=(target_user, row, write_context, "text_input", row.get("gmap_link", "")),
                    ).start()
                    _delete_pending_text_state(sid)
                    PENDING_TEXT_STATE.pop(sid, None)
                    line_bot_api.reply_message(tk, TextSendMessage(f"已寫入食記：{row.get('店家名稱', '店家')}"))
                    return 'OK'

                _delete_pending_text_state(sid)
                PENDING_TEXT_STATE.pop(sid, None)
                line_bot_api.reply_message(tk, TextSendMessage('了解，這則先不寫入。'))
                return 'OK'

            if postback_data.startswith(('tg_place|', 'tg_report|')):
                callback_context = {
                    "user_id": userId,
                    "actor_line_user_id": actor_line_user_id,
                    "chat_type": source_type,
                    "chat_group_id": group_id,
                }
                handler_fn = (
                    handle_place_carousel_postback
                    if postback_data.startswith('tg_place|')
                    else handle_place_report_postback
                )
                messages = handler_fn(_parse_postback_kv(postback_data), callback_context)
                line_bot_api.reply_message(tk, messages[0] if len(messages) == 1 else messages)
                return 'OK'

            if postback_data.startswith('tg_type|'):
                parts = postback_data.split('|')[1:]
                kv = {}
                for part in parts:
                    if '=' in part:
                        key, value = part.split('=', 1)
                        kv[key] = value
                sid = str(kv.get('sid') or '').strip()
                selected_type = str(kv.get('type') or '').strip()
                try:
                    messages = consume_place_type_confirmation(
                        sid,
                        selected_type,
                        {
                            "user_id": userId,
                            "actor_line_user_id": actor_line_user_id,
                            "chat_type": source_type,
                            "chat_group_id": group_id,
                        },
                    )
                except (KeyError, PermissionError):
                    line_bot_api.reply_message(tk, TextSendMessage('這筆待確認地點已過期或不屬於目前對話，請重新貼一次連結。'))
                    return 'OK'
                except ValueError:
                    line_bot_api.reply_message(tk, TextSendMessage('請從餐廳、景點或飯店中選擇一種地點類型。'))
                    return 'OK'
                line_bot_api.reply_message(tk, messages[0] if len(messages) == 1 else messages)
                return 'OK'

        message = event.get('message', {})
        msg_type = message.get('type', '')

        print("type:" + msg_type)
        if msg_type=='text':
            print("Add mod")
            msg = message.get('text', '')
            print(msg)
            print(userId)

            report = re.fullmatch(r"回報地點 ([a-f0-9]{32})", msg.strip())
            if report and source_type == "user":
                messages = handle_place_report_postback({"shared": report[1]}, {"user_id": userId})
                line_bot_api.reply_message(tk, messages[0])
                return "OK"

            hoja_command = _parse_hoja_command(msg) if _looks_like_hoja_command_candidate(msg) else None
            if not hoja_command:
                hoja_command = _parse_semantic_hoja_command(
                    msg,
                    source_type=source_type,
                    actor_line_user_id=actor_line_user_id,
                )
            if hoja_command:
                reply_payload = _handle_hoja_command(
                    hoja_command,
                    source_type=source_type,
                    user_id=userId,
                    group_id=group_id,
                    group_name=group_name,
                    actor_line_user_id=actor_line_user_id,
                )
                if reply_payload:
                    line_bot_api.reply_message(tk, reply_payload)
                    return 'OK'

            pending_notebook_reply = _consume_pending_notebook_name(
                msg,
                source_type=source_type,
                user_id=userId,
                group_id=group_id,
                group_name=group_name,
                actor_line_user_id=actor_line_user_id,
            )
            if pending_notebook_reply:
                line_bot_api.reply_message(tk, pending_notebook_reply)
                return 'OK'

            draw_cmd = _parse_tanchigou_draw_command(msg)
            if draw_cmd:
                current_notebook_id = _get_current_notebook_id(
                    source_type=source_type,
                    user_id=userId,
                    group_id=group_id,
                    group_name=group_name,
                )
                reply_payload = _handle_group_draw_command(userId, draw_cmd, notebook_id=current_notebook_id)
                line_bot_api.reply_message(tk, reply_payload)
                return 'OK'

            if source_type == 'group' and group_id:
                if not _is_group_reply_enabled(group_id):
                    return 'OK'

                # 群組內避免太吵：純文字非指令、非抽籤、非網址一律不回
                if not _extract_first_url(msg):
                    if _looks_like_markdown_document(msg):
                        try:
                            document_url = _create_markdown_document(
                                msg,
                                group_id=group_id,
                                actor_user_id=actor_line_user_id,
                                event_id=str(message.get("id") or ""),
                            )
                            line_bot_api.reply_message(tk, TextSendMessage(f"已整理成文件：\n{document_url}"))
                        except Exception as err:
                            print(f"Markdown document creation failed: {type(err).__name__}: {err}")
                            line_bot_api.reply_message(tk, TextSendMessage("這份 Markdown 文件暫時無法建立，請稍後再試。"))
                        return 'OK'
                    return 'OK'

            print("---------------------------")
            if source_type != 'group' and not _extract_first_url(msg):
                if _should_block_for_daily_quota(quota_line_user_id, DAILY_QUOTA_USAGE_TEXT):
                    line_bot_api.reply_message(tk, TextSendMessage(DAILY_NLP_LIMIT_EXCEEDED_REPLY))
                    return 'OK'
                if _is_daily_quota_limited_user(quota_line_user_id):
                    _increment_daily_quota_usage(quota_line_user_id, DAILY_QUOTA_USAGE_TEXT)
                non_url_reply = _try_handle_non_url_restaurant_text(
                    msg,
                    userId,
                    source_type,
                    actor_line_user_id=actor_line_user_id,
                    group_id=group_id,
                    group_name=group_name,
                )
                if non_url_reply:
                    line_bot_api.reply_message(tk, non_url_reply)
                    return 'OK'
            input_urls = _extract_urls(msg, deduplicate=False)
            if len(input_urls) > URL_MESSAGE_MAX_LINKS:
                line_bot_api.reply_message(tk, TextSendMessage(URL_MESSAGE_LIMIT_REPLY))
                return 'OK'
            urls = list(dict.fromkeys(input_urls))
            if urls:
                if not any(_is_google_maps_url(url) for url in urls) and _should_block_for_daily_quota(quota_line_user_id, DAILY_QUOTA_USAGE_LINK):
                    line_bot_api.reply_message(tk, TextSendMessage(DAILY_NLP_LIMIT_EXCEEDED_REPLY))
                    return 'OK'
                push_target = group_id if source_type == "group" else source.get("roomId", "") if source_type == "room" else userId
                if not push_target:
                    line_bot_api.reply_message(tk, TextSendMessage("目前無法確認回覆對象，請稍後再試一次。"))
                    return 'OK'
                delivery_kwargs = {}
                event_id = str(event.get('webhookEventId') or message.get('id') or '')
                if len(urls) == 1 and event_id and url_reply_enabled(source_type, userId):
                    try:
                        claimed = claim_event(_get_db_connection, event_id)
                    except Exception:
                        # Use the existing webhook error reply; do not start an
                        # unclaimed job when deduplication storage is unavailable.
                        raise
                    if not claimed:
                        return 'OK'
                    delivery = ReplyDelivery(line_bot_api, push_target, tk, received_at,
                                             event_id, _get_db_connection)
                    delivery.record('processing')
                    delivery_kwargs['delivery'] = delivery
                    if os.getenv('HOJA_URL_LOADING_ENABLED', '0') == '1':
                        threading.Thread(target=_show_url_loading, args=(push_target,), daemon=True).start()
                dispatch = _dispatch_url_batch_async if len(urls) > 1 else _dispatch_url_message_async
                dispatch(
                    line_bot_api,
                    push_target,
                    urls if len(urls) > 1 else urls[0],
                    userId,
                    quota_line_user_id=quota_line_user_id,
                    source_type=source_type,
                    group_id=group_id,
                    group_name=group_name,
                    actor_line_user_id=actor_line_user_id,
                    **delivery_kwargs,
                )
                return 'OK'
            reply = categorize_url(
                msg,
                userId,
                quota_line_user_id=quota_line_user_id,
                source_type=source_type,
                group_id=group_id,
                group_name=group_name,
                actor_line_user_id=actor_line_user_id,
            )
            print(reply)
            if isinstance(reply, dict):
                if source_type == 'group' and reply.get("silent_group"):
                    return 'OK'
                if reply.get("multi_select_sid"):
                    sid = str(reply.get("multi_select_sid"))
                    state = MULTI_SELECT_STATE.get(sid) or _get_multi_select_state(sid)
                    if state:
                        MULTI_SELECT_STATE[sid] = state
                        reply_payload = _build_multi_select_flex(state)
                    else:
                        reply_payload = TextSendMessage("多選清單已過期，請重貼一次連結。")
                else:
                    if reply.get("quota_success") and _is_daily_quota_limited_user(quota_line_user_id):
                        _increment_daily_quota_usage(quota_line_user_id, DAILY_QUOTA_USAGE_LINK)
                    reply_text = str(reply.get("text", "")).strip() or "處理完成"
                    link = reply.get("gmap_link")
                    shop_name = reply.get("shop_name", "")
                    detail_url = ""
                    notebook_name = ""
                    if link and not _is_unknown_value(link):
                        current_notebook_id = _get_current_notebook_id(
                            source_type=source_type,
                            user_id=userId,
                            group_id=group_id,
                            group_name=group_name,
                        )
                        detail_url = _build_restaurant_detail_url(
                            actor_line_user_id if source_type == "group" else userId,
                            reply.get("location_id", ""),
                            notebook_id=current_notebook_id,
                            chat_context=source_type if source_type == "group" else "",
                            chat_group_id=group_id if source_type == "group" else "",
                        ) or _build_food_journal_url(reply, notebook_id=current_notebook_id)
                        notebook_name = _notebook_display_name(current_notebook_id)
                    if _reply_has_place_data(reply):
                        payloads = _build_restaurant_success_message(
                            reply,
                            food_journal_url=detail_url,
                            line_user_id=userId,
                            notebook_name=notebook_name,
                        )
                    else:
                        payloads = [TextSendMessage(reply_text)]
                    super_bad_reply = _build_super_bad_reply(reply)
                    if super_bad_reply:
                        payloads.append(super_bad_reply)

                    reply_payload = payloads[0] if len(payloads) == 1 else payloads
            else:
                reply_payload = TextSendMessage(str(reply))

        elif msg_type=='image':
            # Groups share photos constantly; only OCR images sent to the bot 1:1.
            if source_type != 'user':
                return 'OK'
            if _should_block_for_daily_quota(quota_line_user_id, DAILY_QUOTA_USAGE_TEXT):
                line_bot_api.reply_message(tk, TextSendMessage(DAILY_NLP_LIMIT_EXCEEDED_REPLY))
                return 'OK'
            line_bot_api.reply_message(tk, TextSendMessage(IMAGE_OCR_ACK_REPLY))
            _dispatch_image_message_async(
                line_bot_api,
                userId,
                str(message.get('id') or ''),
                userId,
                quota_line_user_id=quota_line_user_id,
                source_type=source_type,
                group_id=group_id,
                group_name=group_name,
                actor_line_user_id=actor_line_user_id,
            )
            return 'OK'

        elif msg_type=='location':
            print("Find mod-1\n")
            #print("json_data->" + json_data)
            latitude = json_data['events'][0]['message']['latitude'] 
            longitude = json_data['events'][0]['message']['longitude'] 
            geo_manager = GeoManager()
            # describe_shops=geo_manager.find_near_shops(lat=float(latitude), lng=float(longitude), user_id=userId)
            print("Find mod-2\n")
            current_notebook_id = _get_current_notebook_id(
                source_type=source_type,
                user_id=userId,
                group_id=group_id,
                group_name=group_name,
            )
            flex_message = FlexSendMessage(
                alt_text='超連結訊息',
                contents={
                "type": "bubble",
                "styles": {"body": {"backgroundColor": FLEX_COLOR_BG}},
                "body": {
                    "type": "box",
                    "layout": "vertical",
                    "contents": [
                    {
                        "type": "text",
                        "text": "這些是你之前在IG上滑到的好東西:",
                        "weight": "bold",
                        "size": "md",
                        "color": FLEX_COLOR_TEXT
                    },
                    {
                        "type": "button",
                        "style": "primary",
                        "color": FLEX_COLOR_PRIMARY,
                        "height": "sm",
                        "action": {
                        "type": "uri",
                        "label": "打開列表",
                         "uri": web_url(
                            "/u/redirect?lat={}&lng={}&notebook_id={}"
                            "{}"
                         ).format(
                            latitude,
                            longitude,
                            current_notebook_id,
                            "&chat_context=group&chat_group_id={}".format(group_id)
                            if source_type == "group" and group_id
                            else "&chat_context=user"
                         )
                        }
                    }
                    ]
                }
                }
            )
            print("Find mod-3\n")
            describe_shops = "http://hojadaog.findbylocation:5000/"
            print("Find mod-4\n")

            #print(describe_shops)
            #reply = describe_shops
            reply = "Hoja已經幫你整理出附近有哪些你存過的店家啦！"
            reply_payload = [flex_message, TextSendMessage(reply)]
            #line_bot_api.reply_message(tk, flex_message)

            #check_and_create_table(str(userId))
        else:
            if source_type == 'user':
                reply_payload = TextSendMessage(
                    "愚昧人若靜默不言也可算為智慧；閉口不說也可算為聰明。（箴言 17:28）"
                )
            else:
                return 'OK'

        if reply_payload:
            line_bot_api.reply_message(tk, reply_payload)
            if isinstance(reply, dict) and reply.get("super_bad_pending"):
                push_target = group_id if source_type == "group" and group_id else userId
                threading.Thread(
                    target=_push_async_super_bad_warning,
                    args=(line_bot_api, push_target, reply, reply.get("google_strategy")),
                    daemon=True,
                ).start()
            if isinstance(reply, dict) and reply.get("location_id"):
                threading.Thread(
                    target=_prefetch_parking_cache_for_reply,
                    args=(userId, reply),
                    daemon=True,
                ).start()
    except PermissionError:
        print(f"[notebook-access] denied actor={audit_context.get('actor_line_user_id', '')} event={audit_context.get('correlation_id', '')}", flush=True)
        if line_bot_api and tk:
            line_bot_api.reply_message(tk, TextSendMessage("沒有這本食記的存取權限，請使用有效的分享連結加入。"))
    except Exception as err:
        traceback.print_exc()
        try:
            print(sanitize_payload(json.loads(body)))
        except Exception:
            print("<unparseable LINE webhook body>")

        fail_reason = str(err).strip() or "未知錯誤"
        if len(fail_reason) > 120:
            fail_reason = fail_reason[:120] + "..."
        fail_reply = (
            "嗚汪…貪吃狗剛剛在路上跌了一跤，這次沒成功處理🥲\n"
            f"失敗原因：{fail_reason}\n"
            "你可以換一個連結再丟我，或等我站起來再試一次！"
        )

        try:
            if not line_bot_api and LINE_CHANNEL_ACCESS_TOKEN:
                if underlying_line_bot_api is None:
                    underlying_line_bot_api = LineBotApi(LINE_CHANNEL_ACCESS_TOKEN)
                if not audit_context:
                    try:
                        payload = json.loads(body)
                        audit_event = (payload.get("events") or [{}])[0]
                        audit_context = build_audit_context(audit_event)
                    except Exception:
                        audit_context = build_audit_context({"type": "webhook_error"})
                line_bot_api = AuditedLineBotApi(underlying_line_bot_api, audit_context)

            if not tk:
                payload = json.loads(body)
                tk = payload.get("events", [{}])[0].get("replyToken", "")

            if line_bot_api and tk:
                line_bot_api.reply_message(tk, TextSendMessage(fail_reply))
        except Exception:
            traceback.print_exc()

    return 'OK'                                              # ?? Webhook ??,????


@app.route("/debug/google-enrich", methods=["GET"])
def debug_google_enrich():
    remote_addr = request.remote_addr or ""
    if remote_addr not in {"127.0.0.1", "::1"}:
        return jsonify({"ok": False, "error": "forbidden"}), 403

    shop_name = request.args.get("name", "").strip()
    address = request.args.get("addr", "").strip()
    if not shop_name and not address:
        return jsonify({"ok": False, "error": "missing name/addr"}), 400

    print(f"/debug/google-enrich request: name={shop_name}, addr={address}")
    geo_manager = GeoManager()
    result = geo_manager.enrich_restaurant_with_google(shop_name=shop_name, address=address)
    print(f"/debug/google-enrich result: {result}")
    return jsonify({"ok": True, "input": {"name": shop_name, "addr": address}, "result": result})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)
