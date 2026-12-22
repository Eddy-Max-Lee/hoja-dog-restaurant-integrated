from flask import Flask, render_template, jsonify, request, redirect, url_for, session, Response, make_response, send_from_directory, has_request_context
from werkzeug.middleware.proxy_fix import ProxyFix
from datetime import date, datetime, timedelta, timezone
import time
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sys
import threading
import uuid
from urllib.parse import quote as url_quote
from difflib import SequenceMatcher
from urllib.parse import parse_qs, urlencode, quote, urlsplit
from itsdangerous import URLSafeSerializer, URLSafeTimedSerializer, BadSignature, SignatureExpired

import psycopg2
import requests
from collections import Counter
from collections.abc import Mapping
from collections import OrderedDict
from html import escape as xml_escape
from psycopg2 import sql
from psycopg2.extras import RealDictCursor

RECORDER_SRC_DIR = os.getenv("RECORDER_SRC_DIR", os.path.abspath(os.path.join(os.path.dirname(__file__), "../bot/src")))
if os.path.isdir(RECORDER_SRC_DIR) and RECORDER_SRC_DIR not in sys.path:
    sys.path.insert(0, RECORDER_SRC_DIR)

from env_loader import load_env, required_secret

load_env()

from notebook_access import (resolve_notebook as authorized_notebook, list_notebooks as authorized_notebooks,
                             grant_member, sync_group_notebook, verify_group_member, observe_group_member)
from linebot import LineBotApi

from hoja_place_core import ImportRequest, PlaceCandidate
from hoja_place_core.repository import PlaceRepository
from hoja_place_core.service import PlaceImportService
from parking_cache import fetch_nearby_parking_lots
import place_share
if __package__:
    from .booking_voice_filter import filter_voai_wav
else:
    from booking_voice_filter import filter_voai_wav

app = Flask(__name__)
# nginx 會把 /platform/foodiedog 前綴拿掉再轉過來，並用 X-Forwarded-Prefix 告知前綴。
# 交給 ProxyFix 設定 SCRIPT_NAME 後，url_for 和 request.script_root 都會自動帶上前綴；
# 沒有這個 header 時 script_root 是空字串，行為跟搬遷前一樣。
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1, x_prefix=1)
# twtools.xyz 上還有其他 Flask 服務，預設的 "session" cookie 名稱會互相覆蓋。
app.config["SESSION_COOKIE_NAME"] = "foodiedog_session"
# The join-Muse flow arrives through a cross-site redirect chain inside
# embedded browsers (Muse app -> consent -> LINE login -> callback ->
# consent). Lax cookies set/sent in that chain are not reliably kept,
# so allow cross-site sending; Secure is required with SameSite=None
# and production is HTTPS-only.
app.config["SESSION_COOKIE_SAMESITE"] = "None"
app.config["SESSION_COOKIE_SECURE"] = True
# gunicorn 以 main:app 匯入，底部那段 app.run(debug=...) 不會執行，所以 app.debug 永遠是
# False，而 Jinja 的 auto_reload 預設跟著 debug 走 —— 模板會被永久快取在 worker 記憶體裡，
# 改了 templates/*.html 卻要重啟才會生效。明確打開，讓模板依 mtime 自動重新載入。
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.jinja_env.auto_reload = True
app.secret_key = os.getenv("FLASK_SECRET_KEY")
if not app.secret_key or app.secret_key.startswith("REPLACE_WITH_"):
    raise RuntimeError("Set FLASK_SECRET_KEY in the shared environment file")

USER_ID_PATTERN = re.compile(r"^[A-Za-z0-9_:\-]{1,128}$")
NOTEBOOK_ID_PATTERN = re.compile(r"^(personal|group):[A-Za-z0-9_:\-]{1,120}$")
DEFAULT_FALLBACK_LAT = 24.78682
DEFAULT_FALLBACK_LNG = 120.99924
DEFAULT_MAX_DISTANCE_KM = 10.0
ALLOWED_MAX_DISTANCE_KM = {2.5, 5.0, 10.0, 15.0, 20.0, 50.0}
ADMIN_LINE_USER_ID = os.getenv("ADMIN_LINE_USER_ID", "").strip()
# 對外的網站根網址（不含結尾斜線）。給不經過 nginx 的內部呼叫產生對外連結用；
# 搬到 /platform/foodiedog 時改成 https://twtools.xyz/platform/foodiedog。
HOJA_PUBLIC_BASE_URL = (os.getenv("HOJA_PUBLIC_BASE_URL") or "https://twtools.xyz").strip().rstrip("/")
HOJA_INTRO_URL = (os.getenv("HOJA_INTRO_URL") or f"{HOJA_PUBLIC_BASE_URL}/").strip()
HOJA_BOT_IMAGE_DIR = os.getenv("HOJA_IMAGE_DIR", os.path.abspath(os.path.join(os.path.dirname(__file__), "../bot/image")))
HOJA_PREVIEW_IMAGE_DIR = os.path.join(HOJA_BOT_IMAGE_DIR, "previews")
_PREVIEW_IMAGE_FILENAME_RE = re.compile(r"^[a-f0-9]{32}\.(?:jpg|jpeg|png|webp|gif)$", re.IGNORECASE)
ALLOWED_HELP_IMAGE_FILES = {"1-intro-location.png"}


class NormalizedPlaceReadUnavailable(RuntimeError):
    """A requested normalized read cannot safely be served by this deployment."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code

SEARCH_TAG_SEEDS = [
    # 熱門菜系與異國料理
    "台式料理", "日式料理", "韓式料理", "泰式料理", "義式料理", "美式料理", "越式料理", "港式飲茶", "粵菜", "川菜",
    "湘菜", "滬菜", "東南亞料理", "印度料理", "法式料理", "西班牙料理", "墨西哥料理", "土耳其料理", "希臘料理", "地中海料理",
    "歐式小館", "英式酒吧料理", "新加坡料理", "馬來西亞料理", "雲南料理", "穆斯林友善", "清真認證", "夏威夷拌飯", "融合料理", "在地美食",
    # 餐點種類與品項
    "火鍋", "燒肉", "拉麵", "壽司", "漢堡", "披薩", "義大利麵", "牛排", "炸雞", "滷味",
    "串燒", "居酒屋", "咖哩", "便當", "水餃鍋貼", "粥品", "涼麵", "鐵板燒", "早午餐", "下午茶",
    "甜點", "麵包烘焙", "冰品豆花", "咖啡", "手搖飲料",
    # 飲食習慣與健康趨勢
    "素食", "蔬食", "全素純素", "蛋奶素", "健康餐健身餐", "低卡", "低脂", "生酮飲食", "無麩質", "有機料理",
    "沙拉", "果汁奶昔", "燕麥碗", "高蛋白", "輕食",
    # 用餐情境與服務特色
    "適合多人聚餐", "家庭友善", "親子餐廳", "寵物友善", "約會餐廳", "適合獨自用餐", "工作友善", "不限時", "景觀餐廳", "老宅建築",
    "酒吧餐酒館", "深夜食堂", "24小時營業", "露天座位", "現場音樂", "提供外帶", "得來速", "接受預約", "米其林推薦", "必比登推介",
    # 價格與優惠標籤
    "平價美食", "高性價比", "銅板美食", "奢華料理", "買一送一", "滿額折抵", "UberOne專屬", "免運費", "限量供應", "新開幕",
]
ADDRESS_LIKE_KEYWORDS = {"路", "街", "巷", "段", "號", "市", "區", "縣", "鄉", "鎮", "地址"}
TW_TIMEZONE = timezone(timedelta(hours=8))


@app.after_request
def _protect_private_notebook_response(response):
    # Only allowlisted, public help artwork is identical for every account.
    if request.endpoint == "hoja_help_image" and response.status_code in (200, 304):
        return response
    user_id = _current_user_id()
    if user_id:
        response.headers["Cache-Control"] = "private, no-store"
        response.vary.add("Cookie")
    if user_id and response.status_code in {403, 404}:
        print(f"[notebook-access] rejected actor={user_id} endpoint={request.endpoint} status={response.status_code}", flush=True)
    return response


def _get_db_connection():
    return psycopg2.connect(
        dbname=os.getenv("POSTGRES_DB", "hoja"),
        user=os.getenv("POSTGRES_USER", "postgres"),
        password=required_secret("POSTGRES_PASSWORD"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=os.getenv("POSTGRES_PORT", "5432"),
    )


def _place_import_service(connection):
    """Create a Web-owned adapter around the normalized place repository.

    The request already contains the Google search result, so this adapter does
    not make provider calls.  Schema migrations are deployment work owned by
    ``hoja_place_core.schema``; this factory deliberately neither connects nor
    migrates during module import.
    """
    def use_supplied_candidate(candidate, _source):
        if candidate is None:
            raise ValueError("Google location imports require a place candidate")
        return candidate, 0

    return PlaceImportService(PlaceRepository(connection), use_supplied_candidate)


def _is_valid_user_id(line_user_id: str) -> bool:
    return bool(line_user_id and USER_ID_PATTERN.fullmatch(line_user_id))


def _is_valid_notebook_id(notebook_id: str) -> bool:
    return bool(notebook_id and NOTEBOOK_ID_PATTERN.fullmatch(notebook_id))


def _safe_table_id(raw: str, prefix: str = "") -> str:
    base = re.sub(r"[^A-Za-z0-9_]", "_", str(raw or ""))
    if not base:
        base = "unknown"
    table_name = f"{prefix}{base}"[:120]
    if table_name and table_name[0].isdigit():
        table_name = f"t_{table_name}"
    return table_name


def _parse_notebook_id(notebook_id: str):
    if not _is_valid_notebook_id(notebook_id):
        return None, None
    notebook_type, owner_id = notebook_id.split(":", 1)
    return notebook_type, owner_id


def _parse_float(value, fallback):
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _google_import_source_url(google_url, provider_place_id, title, address):
    """Return a stable Google Maps source URL for a Web place import.

    A search-result URL is usable only when it is an HTTP(S) Google Maps URL.
    When clients omit that URL but provide Google's opaque place ID, construct
    a canonical Maps deep link so distinct places cannot collapse onto an
    empty-source identity.
    """
    source_url = str(google_url or "").strip()
    place_id = str(provider_place_id or "").strip()
    if source_url:
        parsed = urlsplit(source_url)
        host = (parsed.hostname or "").lower()
        is_maps_shortlink = host == "maps.app.goo.gl"
        is_google_maps_host = bool(re.fullmatch(r"(?:www\.|maps\.)?google\.(?:com|com\.[a-z]{2}|co\.[a-z]{2}|[a-z]{2,3})", host))
        is_maps_path = parsed.path == "/maps" or parsed.path.startswith("/maps/")
        query = parse_qs(parsed.query, keep_blank_values=True)
        query_place_ids = {value.strip() for value in query.get("query_place_id", ()) if value.strip()}
        q_place_ids = {
            match.group(1)
            for value in query.get("q", ())
            if (match := re.fullmatch(r"\s*place_id:([^\s]+)\s*", value))
        }
        url_place_ids = query_place_ids | q_place_ids
        if place_id and url_place_ids and url_place_ids != {place_id}:
            raise ValueError("googleUrl query_place_id does not match placeId")
        has_query_place_id = bool(url_place_ids)
        has_query = any(value.strip() for value in query.get("query", ()))
        place_path = parsed.path.split("/place/", 1)
        has_place_path = len(place_path) == 2 and bool(place_path[1].split("/", 1)[0].strip())
        has_place_evidence = has_query_place_id or has_query or has_place_path
        if parsed.scheme in {"http", "https"} and (
            is_maps_shortlink or (is_google_maps_host and is_maps_path and has_place_evidence)
        ):
            return source_url
    if place_id:
        query = " ".join(part for part in (str(title or "").strip(), str(address or "").strip()) if part)
        return "https://www.google.com/maps/search/?" + urlencode(
            {"api": "1", "query": query, "query_place_id": place_id}
        )
    raise ValueError("googleUrl or placeId is required")


_UNKNOWN_VALUES = {"", "unknown", "未知", "不知道", "none", "null", "本狗勾分析不出來"}


def _is_blank_value(value):
    return str(value or "").strip().lower() in _UNKNOWN_VALUES


def _split_contact(raw_text):
    """Split the stored 預約方式 string into a dialable phone and a website.

    Stored shape is "電話: 02-27521234；官網: https://..." but older rows are
    free text, so anything we cannot confidently parse comes back as `other`
    and the template renders it as plain text instead of a broken link.
    """
    text = str(raw_text or "").strip()
    if _is_blank_value(text):
        return {"phone": "", "phoneHref": "", "website": "", "other": ""}

    website = ""
    match = re.search(r"https?://[^\s；;，,]+", text)
    if match:
        website = match.group(0).rstrip(".,)）")

    phone = ""
    match = re.search(r"(?<!\d)(0\d{1,3}[-\s]?\d{3,4}[-\s]?\d{3,4})(?!\d)", text)
    if match:
        phone = match.group(1).strip()

    other = ""
    if not phone and not website:
        other = text

    return {
        "phone": phone,
        "phoneHref": re.sub(r"[^\d+]", "", phone),
        "website": website,
        "other": other,
    }


def _ai_labels_from_detail(detail_json):
    """ai_labels are generated for the LINE Flex reply and are not persisted for
    every row, so the label strip is rendered only when they really exist."""
    if not isinstance(detail_json, dict):
        return []
    raw = detail_json.get("ai_labels")
    if isinstance(raw, str):
        raw = re.split(r"[|｜、,，\n]+", raw)
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out[:5]


def _split_recommended_dishes(raw_text):
    if not raw_text:
        return []
    pieces = []
    seen = set()
    for part in re.split(r"[\n\r,，、；;]+", str(raw_text or "")):
        item = str(part or "").strip(" ・•\t")
        if not item or item in seen:
            continue
        seen.add(item)
        pieces.append(item)
    return pieces


# Google Places 的 day 是週日=0，datetime.weekday() 是週一=0
_WEEKDAY_ZH = ["週日", "週一", "週二", "週三", "週四", "週五", "週六"]
_MINUTES_PER_DAY = 24 * 60
_MINUTES_PER_WEEK = 7 * _MINUTES_PER_DAY
_CLOSING_SOON_MINUTES = 60


def _google_weekday(moment):
    return (moment.weekday() + 1) % 7


def _place_timezone(structured):
    """餐廳所在地的時區。

    Google Places 在 Place Details 回的是 utcOffsetMinutes（固定偏移，不是 IANA
    時區代碼），抓取時就一併存進 opening_hours_structured 了，所以這裡不需要再
    打任何 API。拿不到就退回台北時間。

    代價是日光節約時間被凍結在抓取當下：東京、台北這類沒有 DST 的地方沒問題，
    巴黎在冬天記錄、夏天查看會差一小時。要完全正確需要 IANA 時區代碼，而那得另
    外打 Google Time Zone API。
    """
    if isinstance(structured, dict):
        raw = structured.get("utc_offset_minutes")
        if raw is not None:
            try:
                minutes = int(raw)
            except (TypeError, ValueError):
                minutes = None
            if minutes is not None and -720 <= minutes <= 840:
                return timezone(timedelta(minutes=minutes))
    return TW_TIMEZONE


def _clock_text(info):
    try:
        return "{:02d}:{:02d}".format(int(info.get("hour", 0) or 0), int(info.get("minute", 0) or 0))
    except (TypeError, ValueError, AttributeError):
        return ""


def _period_bounds(period):
    """把一段營業時間換算成「一週內的分鐘區間」。

    回傳 (start, end, open_info, close_info)；end 為 None 代表全天營業。
    收盤時間小於等於開店時間的（例如 18:00–02:00）會加一週，代表跨日。
    """
    if not isinstance(period, dict):
        return None
    open_info = period.get("open")
    close_info = period.get("close")
    if not isinstance(open_info, dict) or open_info.get("day") is None:
        return None
    try:
        start = (
            int(open_info["day"]) * _MINUTES_PER_DAY
            + int(open_info.get("hour", 0) or 0) * 60
            + int(open_info.get("minute", 0) or 0)
        )
    except (TypeError, ValueError):
        return None

    if not isinstance(close_info, dict) or close_info.get("day") is None:
        return (start, None, open_info, None)

    try:
        end = (
            int(close_info["day"]) * _MINUTES_PER_DAY
            + int(close_info.get("hour", 0) or 0) * 60
            + int(close_info.get("minute", 0) or 0)
        )
    except (TypeError, ValueError):
        return None
    if end <= start:
        end += _MINUTES_PER_WEEK
    return (start, end, open_info, close_info)


def _resolve_open_state(structured, now=None):
    """依現在時間即時判斷是否營業。

    只相信 `periods`（每週的開關時段，抓取時就存進 DB 了）。`open_now` 是抓取
    當下的快照，隔天就可能是錯的，所以不拿來當現在的狀態。沒有 periods 時回
    "unknown"，UI 就不顯示狀態，而不是顯示一個會過期的答案。
    """
    unknown = {"state": "unknown", "label": "", "detail": ""}
    if not isinstance(structured, dict):
        return unknown
    periods = structured.get("periods")
    if not isinstance(periods, list) or not periods:
        return unknown

    bounds = [item for item in (_period_bounds(period) for period in periods) if item]
    if not bounds:
        return unknown

    # periods 的 day/hour 是「餐廳當地時間」，所以現在時間也要換算到當地才能比
    place_tz = _place_timezone(structured)
    moment = (now or datetime.now(timezone.utc)).astimezone(place_tz)
    foreign = place_tz.utcoffset(None) != TW_TIMEZONE.utcoffset(None)
    suffix = "（當地時間）" if foreign else ""
    now_abs = _google_weekday(moment) * _MINUTES_PER_DAY + moment.hour * 60 + moment.minute

    for start, end, _open_info, _close_info in bounds:
        if end is None:
            return {"state": "open", "label": "24 小時營業", "detail": ""}

    for start, end, _open_info, close_info in bounds:
        # 跨週的時段（週六深夜開到週日凌晨）要把「現在」往後推一週再比一次
        for shift in (0, _MINUTES_PER_WEEK):
            if start <= now_abs + shift < end:
                remaining = end - (now_abs + shift)
                close_text = _clock_text(close_info)
                detail = "{} 打烊{}".format(close_text, suffix) if close_text else ""
                if remaining <= _CLOSING_SOON_MINUTES:
                    return {"state": "closing_soon", "label": "即將打烊", "detail": detail}
                return {"state": "open", "label": "營業中", "detail": detail}

    best = None
    for start, _end, open_info, _close_info in bounds:
        delta = (start - now_abs) % _MINUTES_PER_WEEK
        if best is None or delta < best[0]:
            best = (delta, open_info)

    detail = ""
    if best:
        delta, open_info = best
        open_text = _clock_text(open_info)
        if open_text:
            minutes_left_today = _MINUTES_PER_DAY - (moment.hour * 60 + moment.minute)
            try:
                open_day = int(open_info["day"]) % 7
            except (TypeError, ValueError, KeyError):
                open_day = None
            if delta < minutes_left_today:
                detail = "今天 {} 營業{}".format(open_text, suffix)
            elif open_day is not None and open_day == (_google_weekday(moment) + 1) % 7:
                detail = "明天 {} 營業{}".format(open_text, suffix)
            elif open_day is not None:
                detail = "{} {} 營業{}".format(_WEEKDAY_ZH[open_day], open_text, suffix)
            else:
                detail = "{} 營業{}".format(open_text, suffix)

    return {"state": "closed", "label": "已打烊", "detail": detail}


def _build_opening_hours_view_model(structured, fallback_text=""):
    view = {"openNowLabel": "", "openNowDetail": "", "openState": "unknown", "rows": []}
    if not isinstance(structured, dict):
        structured = {}

    state = _resolve_open_state(structured)
    view["openState"] = state["state"]
    view["openNowLabel"] = state["label"]
    view["openNowDetail"] = state["detail"]

    descriptions = structured.get("weekday_descriptions") or []
    today_index = datetime.now(_place_timezone(structured)).weekday()
    for index, line in enumerate(descriptions):
        text = str(line or "").strip()
        if not text:
            continue
        if ":" in text:
            label, hours = text.split(":", 1)
        else:
            label, hours = text, ""
        view["rows"].append(
            {
                "label": str(label).strip(),
                "hours": str(hours).strip() or "未提供",
                "isToday": index == today_index,
            }
        )

    if not view["rows"] and fallback_text:
        view["rows"].append({"label": "營業時間", "hours": str(fallback_text).strip(), "isToday": True})
    return view


def _current_user_id():
    user_id = session.get("line_user_id", "")
    if _is_valid_user_id(user_id):
        return user_id
    return ""


def _ensure_markdown_docs_table(conn):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_markdown_docs (
                doc_id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL,
                owner_user_id TEXT NOT NULL,
                markdown TEXT NOT NULL,
                visibility TEXT NOT NULL DEFAULT 'group',
                revision INTEGER NOT NULL DEFAULT 1,
                source_event_id TEXT UNIQUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )


def _get_markdown_doc(conn, doc_id: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", str(doc_id or "")):
        return None
    _ensure_markdown_docs_table(conn)
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute("SELECT * FROM hoja_markdown_docs WHERE doc_id = %s", (doc_id,))
        return cursor.fetchone()


def _is_markdown_doc_group_member(group_id: str, line_user_id: str) -> bool:
    token = _line_bot_access_token()
    if not token or not _is_valid_user_id(line_user_id) or not _is_valid_group_id(group_id):
        return False
    try:
        response = requests.get(
            f"https://api.line.me/v2/bot/group/{url_quote(group_id, safe='')}/member/{url_quote(line_user_id, safe='')}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=5,
        )
        return response.status_code == 200
    except requests.RequestException as err:
        print(f"Markdown doc membership check failed: {type(err).__name__}")
        return False


def _markdown_doc_access(doc: dict, line_user_id: str) -> tuple[bool, bool]:
    """Return (can_view, can_edit), checking live membership for private docs."""
    if not doc:
        return False, False
    owner = str(doc.get("owner_user_id") or "")
    visibility = str(doc.get("visibility") or "group")
    is_owner = bool(line_user_id and line_user_id == owner)
    if visibility == "public":
        return True, is_owner
    if not line_user_id or not _is_markdown_doc_group_member(str(doc.get("group_id") or ""), line_user_id):
        return False, False
    return True, is_owner


def _markdown_doc_csrf_valid():
    expected = str(session.get("markdown_doc_csrf") or "")
    supplied = str(request.headers.get("X-CSRF-Token") or "")
    return bool(expected and supplied and hmac.compare_digest(expected, supplied))


def _require_admin_user():
    current = _current_user_id()
    if not current:
        return None, (jsonify({"error": "LINE login required"}), 401)
    if current != ADMIN_LINE_USER_ID:
        return None, (jsonify({"error": "Forbidden"}), 403)
    return current, None


def _ensure_user_preferences_table(conn):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_user_preferences (
                id BIGSERIAL PRIMARY KEY,
                line_user_id TEXT NOT NULL UNIQUE,
                account_name TEXT,
                account_password TEXT,
                review_table_name TEXT,
                concern_points TEXT,
                max_distance_km DOUBLE PRECISION,
                google_refresh_token TEXT,
                google_sheet_id TEXT,
                last_center_lat DOUBLE PRECISION,
                last_center_lng DOUBLE PRECISION,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cursor.execute("ALTER TABLE hoja_user_preferences ADD COLUMN IF NOT EXISTS google_refresh_token TEXT")
        cursor.execute("ALTER TABLE hoja_user_preferences ADD COLUMN IF NOT EXISTS google_sheet_id TEXT")
        cursor.execute("ALTER TABLE hoja_user_preferences ADD COLUMN IF NOT EXISTS last_center_lat DOUBLE PRECISION")
        cursor.execute("ALTER TABLE hoja_user_preferences ADD COLUMN IF NOT EXISTS last_center_lng DOUBLE PRECISION")
    conn.commit()


def _ensure_notebook_registry_table(conn):
    """Fail closed unless Recorder deployment prepared the registry schema.

    The Recorder deployment migration owns this application table. Web request
    paths only verify the columns they read, without DDL, writes, or commits.
    """
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT notebook_id, notebook_type, source_table_name, storage_version
            FROM hoja_notebooks
            LIMIT 0
            """
        )


def _ensure_current_notebook_table(conn):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_current_notebooks (
                owner_key TEXT PRIMARY KEY,
                notebook_id TEXT NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _ensure_event_log_table(conn):
    with conn.cursor() as cursor:
        cursor.execute(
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


def _get_current_notebook_id_for_user(
    conn,
    line_user_id: str,
    chat_context: str = "user",
    chat_group_id: str = "",
) -> str:
    if not _is_valid_user_id(line_user_id):
        return ""
    if chat_context == "group":
        _verified_group_api(line_user_id, chat_group_id)
    owner_key = _owner_key_for_chat_context(line_user_id, chat_context, chat_group_id)
    _ensure_current_notebook_table(conn)
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT notebook_id FROM hoja_current_notebooks WHERE owner_key = %s",
            (owner_key,),
        )
        row = cursor.fetchone()
    notebook_id = str(row[0] or "").strip() if row else ""
    if not _is_valid_notebook_id(notebook_id):
        return ""
    return notebook_id if authorized_notebook(conn, line_user_id, notebook_id) else ""


def _is_valid_group_id(group_id: str) -> bool:
    value = str(group_id or "").strip()
    return bool(re.fullmatch(r"[A-Za-z0-9:_-]{6,128}", value))


def _normalize_chat_context(chat_context: str, chat_group_id: str = ""):
    scope = str(chat_context or "").strip().lower()
    group_id = str(chat_group_id or "").strip()
    if scope == "group" and _is_valid_group_id(group_id):
        return "group", group_id
    return "user", ""


def _owner_key_for_chat_context(line_user_id: str, chat_context: str = "user", chat_group_id: str = "") -> str:
    scope, group_id = _normalize_chat_context(chat_context, chat_group_id)
    if scope == "group":
        return f"group:{group_id}"
    return f"user:{line_user_id}"


def _set_current_notebook_for_owner(conn, owner_key: str, notebook_id: str):
    owner = str(owner_key or "").strip()
    notebook = str(notebook_id or "").strip()
    if not owner or not _is_valid_notebook_id(notebook):
        return
    _ensure_current_notebook_table(conn)
    with conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO hoja_current_notebooks (owner_key, notebook_id, updated_at)
            VALUES (%s, %s, NOW())
            ON CONFLICT (owner_key) DO UPDATE SET
                notebook_id = EXCLUDED.notebook_id,
                updated_at = NOW()
            """,
            (owner, notebook),
        )


def _create_group_notebook_from_source(conn, source_notebook: dict, current_user_id: str, group_id: str):
    base_name = str(source_notebook.get("notebook_name") or "食記").strip() or "食記"
    suffix = uuid.uuid4().hex[:8]
    new_notebook_id = f"group:{group_id}:{suffix}"
    new_table_name = _safe_table_id(f"{group_id}_{suffix}", prefix="g_")[:63]
    _ensure_notebook_registry_table(conn)
    _ensure_notebook_members_table(conn)
    _create_review_table_if_missing(conn, new_table_name)
    _ensure_review_table_columns(conn, new_table_name)
    with conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO hoja_notebooks (
                notebook_id, notebook_name, notebook_type,
                owner_group_id, source_table_name, created_at, updated_at
            ) VALUES (%s, %s, 'group', %s, %s, NOW(), NOW())
            """,
            (new_notebook_id, base_name, group_id, new_table_name),
        )
    grant_member(conn, new_notebook_id, current_user_id, "group_notebook_set", group_id)
    _copy_notebook_rows(conn, source_notebook["source_table_name"], new_table_name)
    return {
        "notebook_id": new_notebook_id,
        "notebook_name": base_name,
        "notebook_type": "group",
        "owner_group_id": group_id,
        "source_table_name": new_table_name,
        "display_name": _format_notebook_display_name("group", base_name),
    }


def _delete_personal_notebook(conn, notebook: dict):
    notebook_id = str(notebook.get("notebook_id") or "").strip()
    table_name = str(notebook.get("source_table_name") or "").strip()
    if not notebook_id or not table_name:
        return
    with conn.cursor() as cursor:
        cursor.execute("DELETE FROM hoja_current_notebooks WHERE notebook_id = %s", (notebook_id,))
        cursor.execute("DELETE FROM hoja_notebook_members WHERE notebook_id = %s", (notebook_id,))
        cursor.execute("DELETE FROM hoja_notebook_hidden WHERE notebook_id = %s", (notebook_id,))
        cursor.execute(
            "DELETE FROM hoja_notebook_shares WHERE source_notebook_id = %s OR target_notebook_id = %s",
            (notebook_id, notebook_id),
        )
        cursor.execute("DELETE FROM hoja_location_tags WHERE notebook_id = %s", (notebook_id,))
        cursor.execute("DELETE FROM hoja_notebooks WHERE notebook_id = %s", (notebook_id,))
        cursor.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table_name)))


def _switch_notebook_for_chat_context(
    conn,
    *,
    current_user_id: str,
    notebook: dict,
    chat_context: str,
    chat_group_id: str = "",
    keep_personal_backup=None,
):
    scope, group_id = _normalize_chat_context(chat_context, chat_group_id)
    owner_key = _owner_key_for_chat_context(current_user_id, scope, group_id)

    if scope != "group":
        _set_current_notebook_for_owner(conn, owner_key, notebook["notebook_id"])
        return {
            "current_notebook_id": notebook["notebook_id"],
            "notebook": notebook,
            "chat_context": "user",
            "created_group_copy": False,
        }

    group_api = _verified_group_api(current_user_id, group_id)
    observe_group_member(conn, group_id, current_user_id)

    if notebook.get("notebook_type") == "group" and str(notebook.get("owner_group_id") or "").strip() == group_id:
        sync_group_notebook(conn, group_api, group_id, notebook["notebook_id"], "group_notebook_set")
        _set_current_notebook_for_owner(conn, owner_key, notebook["notebook_id"])
        return {
            "current_notebook_id": notebook["notebook_id"],
            "notebook": notebook,
            "chat_context": "group",
            "created_group_copy": False,
        }

    if notebook.get("notebook_type") != "personal":
        raise ValueError("群組聊天室目前只能直接切換本群的群組食記。")

    if keep_personal_backup is None:
        raise ValueError("KEEP_PERSONAL_BACKUP_REQUIRED")

    if str(notebook.get("owner_user_id") or "").strip() != current_user_id:
        raise PermissionError("只有你自己的個人食記可以共享到群組。")

    group_notebook = _create_group_notebook_from_source(conn, notebook, current_user_id, group_id)
    sync_group_notebook(conn, group_api, group_id, group_notebook["notebook_id"], "group_notebook_set")
    if keep_personal_backup is False:
        _delete_personal_notebook(conn, notebook)
    _set_current_notebook_for_owner(conn, owner_key, group_notebook["notebook_id"])
    return {
        "current_notebook_id": group_notebook["notebook_id"],
        "notebook": group_notebook,
        "chat_context": "group",
        "created_group_copy": True,
    }


def _format_notebook_display_name(notebook_type: str, notebook_name: str | None):
    base = str(notebook_name or "").strip() or "未命名食記"
    return f"［個人］{base}" if notebook_type == "personal" else f"［群組］{base}"


def _create_review_table_if_missing(conn, table_name: str):
    with conn.cursor() as cursor:
        cursor.execute(
            sql.SQL(
                """
                CREATE TABLE IF NOT EXISTS {} (
                    id BIGSERIAL PRIMARY KEY,
                    shop_name TEXT,
                    address TEXT,
                    conclusion TEXT,
                    recomm_dish TEXT,
                    contact TEXT,
                    latitude TEXT,
                    longtitude TEXT,
                    post_url TEXT,
                    post_author TEXT,
                    gmap_link TEXT,
                    opening_hours_text TEXT,
                    opening_hours_raw JSONB,
                    opening_hours_structured JSONB,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            ).format(sql.Identifier(table_name))
        )
    conn.commit()


def _ensure_notebook_members_table(conn):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_notebook_members (
                id BIGSERIAL PRIMARY KEY,
                notebook_id TEXT NOT NULL,
                line_user_id TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(notebook_id, line_user_id)
            )
            """
        )
    conn.commit()


def _ensure_notebook_shares_table(conn):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_notebook_shares (
                token TEXT PRIMARY KEY,
                owner_user_id TEXT NOT NULL,
                source_notebook_id TEXT NOT NULL,
                mode TEXT NOT NULL,
                target_notebook_id TEXT,
                active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _ensure_notebook_hidden_table(conn):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_notebook_hidden (
                id BIGSERIAL PRIMARY KEY,
                notebook_id TEXT NOT NULL,
                line_user_id TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(notebook_id, line_user_id)
            )
            """
        )
    conn.commit()


def _default_personal_notebook_name() -> str:
    display_name = str(session.get("line_display_name") or "").strip()
    return f"{display_name}的收藏" if display_name else "我的收藏"


def _build_unique_notebook_name(conn, current_user_id: str, desired_name: str) -> str:
    base = str(desired_name or "").strip() or "未命名食記"
    with conn.cursor() as cur:
        _ensure_notebook_members_table(conn)
        cur.execute(
            """
            SELECT n.notebook_name
            FROM hoja_notebooks n
            LEFT JOIN hoja_notebook_members m ON n.notebook_id = m.notebook_id
            WHERE (n.notebook_type = 'personal' AND n.owner_user_id = %s)
               OR (n.notebook_type = 'group' AND m.line_user_id = %s)
            """,
            (current_user_id, current_user_id),
        )
        exists = {str(r[0] or "").strip() for r in cur.fetchall() if str(r[0] or "").strip()}

    if base not in exists:
        return base
    i = 2
    while True:
        cand = f"{base} ({i})"
        if cand not in exists:
            return cand
        i += 1


def _upsert_personal_notebook(conn, line_user_id: str):
    notebook_id = f"personal:{line_user_id}"
    table_name = line_user_id
    default_name = _default_personal_notebook_name()
    _ensure_notebook_registry_table(conn)
    _create_review_table_if_missing(conn, table_name)
    with conn.cursor() as cursor:
        cursor.execute(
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
            (notebook_id, default_name, line_user_id, table_name),
        )
        cursor.execute("SELECT notebook_name FROM hoja_notebooks WHERE notebook_id = %s", (notebook_id,))
        row = cursor.fetchone()
        current_name = str(row[0] or "").strip() if row else ""
        if current_name == "我的收藏" and default_name != "我的收藏":
            cursor.execute(
                "UPDATE hoja_notebooks SET notebook_name = %s, updated_at = NOW() WHERE notebook_id = %s",
                (default_name, notebook_id),
            )
    conn.commit()


def _resolve_notebook(conn, current_user_id: str, requested_notebook_id: str | None):
    # Only an omitted selection defaults to the caller's own notebook.
    if requested_notebook_id and not _is_valid_notebook_id(requested_notebook_id):
        return None
    _upsert_personal_notebook(conn, current_user_id)
    _ensure_notebook_members_table(conn)
    _ensure_notebook_hidden_table(conn)
    notebook_id = requested_notebook_id or f"personal:{current_user_id}"
    return authorized_notebook(conn, current_user_id, notebook_id)


def _ensure_review_table_columns(conn, table_name: str, *, commit=True):
    with conn.cursor() as cursor:
        query = sql.SQL(
            """
            ALTER TABLE {}
            ADD COLUMN IF NOT EXISTS location_id TEXT,
            ADD COLUMN IF NOT EXISTS visit_record INTEGER NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS feeling TEXT,
            ADD COLUMN IF NOT EXISTS last_visited_date DATE,
            ADD COLUMN IF NOT EXISTS google_rating DOUBLE PRECISION,
            ADD COLUMN IF NOT EXISTS google_rating_count INTEGER,
            ADD COLUMN IF NOT EXISTS google_review TEXT,
            ADD COLUMN IF NOT EXISTS user_review TEXT,
            ADD COLUMN IF NOT EXISTS google_good_review TEXT,
            ADD COLUMN IF NOT EXISTS google_bad_review TEXT,
            ADD COLUMN IF NOT EXISTS booking_url TEXT,
            ADD COLUMN IF NOT EXISTS promo_summary TEXT,
            ADD COLUMN IF NOT EXISTS opening_hours_text TEXT,
            ADD COLUMN IF NOT EXISTS opening_hours_raw JSONB,
            ADD COLUMN IF NOT EXISTS opening_hours_structured JSONB,
            ADD COLUMN IF NOT EXISTS preview_image_url TEXT,
            ADD COLUMN IF NOT EXISTS preview_image_path TEXT,
            ADD COLUMN IF NOT EXISTS detail_json JSONB,
            ADD COLUMN IF NOT EXISTS parking_cache_json JSONB,
            ADD COLUMN IF NOT EXISTS parking_cache_updated_at TIMESTAMPTZ
            """
        ).format(sql.Identifier(table_name))
        cursor.execute(query)
        cursor.execute(
            sql.SQL(
                """
                UPDATE {}
                SET location_id = md5(
                    lower(COALESCE(BTRIM(shop_name), '')) || '|' ||
                    lower(COALESCE(BTRIM(address), '')) || '|' ||
                    lower(COALESCE(BTRIM(gmap_link), ''))
                )
                WHERE COALESCE(BTRIM(location_id), '') = ''
                """
            ).format(sql.Identifier(table_name))
        )
    if commit:
        conn.commit()


def _copy_notebook_rows(conn, source_table: str, target_table: str):
    _ensure_review_table_columns(conn, source_table)
    _ensure_review_table_columns(conn, target_table)
    with conn.cursor() as cursor:
        cursor.execute(
            sql.SQL(
                """
                INSERT INTO {} (
                    location_id,
                    shop_name, address, conclusion, recomm_dish, contact,
                    latitude, longtitude, post_url, post_author, preview_image_url, preview_image_path, gmap_link,
                    visit_record, feeling, last_visited_date,
                    google_rating, google_rating_count,
                    google_review, user_review,
                    google_good_review, google_bad_review, booking_url, promo_summary,
                    opening_hours_text, opening_hours_raw, opening_hours_structured, detail_json,
                    parking_cache_json, parking_cache_updated_at
                )
                SELECT
                    location_id,
                    shop_name, address, conclusion, recomm_dish, contact,
                    latitude, longtitude, post_url, post_author, preview_image_url, preview_image_path, gmap_link,
                    COALESCE(visit_record, 0), COALESCE(feeling, ''), last_visited_date,
                    google_rating, google_rating_count,
                    google_review, user_review,
                    google_good_review, google_bad_review, booking_url, promo_summary,
                    opening_hours_text, opening_hours_raw, opening_hours_structured, detail_json,
                    parking_cache_json, parking_cache_updated_at
                FROM {}
                """
            ).format(sql.Identifier(target_table), sql.Identifier(source_table))
        )
    conn.commit()


def _ensure_group_votes_table(conn):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_group_votes (
                id BIGSERIAL PRIMARY KEY,
                group_id TEXT NOT NULL,
                shop_name TEXT NOT NULL,
                address TEXT NOT NULL,
                voter_user_id TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(group_id, shop_name, address, voter_user_id)
            )
            """
        )
    conn.commit()


def _ensure_poll_tables(conn):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_polls (
                poll_id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL,
                notebook_id TEXT NOT NULL,
                title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                deadline_at TIMESTAMPTZ NOT NULL,
                created_by TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                closed_at TIMESTAMPTZ
            )
            """
        )
        cursor.execute(
            """
            ALTER TABLE hoja_polls
            ADD COLUMN IF NOT EXISTS settings_json JSONB NOT NULL DEFAULT '{}'::JSONB
            """
        )
        cursor.execute(
            """
            ALTER TABLE hoja_polls
            ADD COLUMN IF NOT EXISTS date_slots_json JSONB NOT NULL DEFAULT '[]'::JSONB
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_poll_options (
                poll_option_id BIGSERIAL PRIMARY KEY,
                poll_id TEXT NOT NULL REFERENCES hoja_polls(poll_id) ON DELETE CASCADE,
                shop_name TEXT NOT NULL,
                address TEXT NOT NULL DEFAULT '',
                location_snapshot JSONB NOT NULL DEFAULT '{}'::JSONB,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                created_by TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                removed_by TEXT,
                removed_at TIMESTAMPTZ,
                UNIQUE(poll_id, shop_name, address)
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_poll_votes (
                id BIGSERIAL PRIMARY KEY,
                poll_id TEXT NOT NULL REFERENCES hoja_polls(poll_id) ON DELETE CASCADE,
                line_user_id TEXT NOT NULL,
                poll_option_id BIGINT REFERENCES hoja_poll_options(poll_option_id) ON DELETE CASCADE,
                date_slot TIMESTAMPTZ,
                voted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(poll_id, line_user_id)
            )
            """
        )
        cursor.execute(
            """
            ALTER TABLE hoja_poll_votes
            ALTER COLUMN poll_option_id DROP NOT NULL
            """
        )
        cursor.execute(
            """
            ALTER TABLE hoja_poll_votes
            ADD COLUMN IF NOT EXISTS date_slot TIMESTAMPTZ
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_poll_activity (
                id BIGSERIAL PRIMARY KEY,
                poll_id TEXT NOT NULL REFERENCES hoja_polls(poll_id) ON DELETE CASCADE,
                actor_user_id TEXT NOT NULL,
                action_type TEXT NOT NULL,
                payload_json JSONB NOT NULL DEFAULT '{}'::JSONB,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _ensure_visit_feedback_table(conn):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_visit_feedback (
                id BIGSERIAL PRIMARY KEY,
                line_user_id TEXT,
                shop_name TEXT,
                shop_id TEXT,
                creator TEXT,
                post_url TEXT,
                rating INT,
                rating_text TEXT,
                compare_choices TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _ensure_admin_tables(conn):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_global_config (
                config_key TEXT PRIMARY KEY,
                config_value TEXT,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_api_usage (
                id BIGSERIAL PRIMARY KEY,
                provider TEXT,
                model TEXT,
                endpoint TEXT,
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                line_user_id TEXT,
                meta_json TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _location_option_key(shop_name: str, address: str) -> str:
    return f"{str(shop_name or '').strip()}\u241f{str(address or '').strip()}"


def _parse_iso_datetime(value: str):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TW_TIMEZONE)
    return parsed.astimezone(timezone.utc)


def _default_poll_deadline():
    now_tw = datetime.now(TW_TIMEZONE)
    preferred = now_tw.replace(hour=20, minute=0, second=0, microsecond=0)
    if preferred <= now_tw + timedelta(minutes=15):
        preferred = now_tw + timedelta(hours=2)
    return preferred.astimezone(timezone.utc)


def _default_poll_title(now_tw: datetime | None = None):
    now_tw = now_tw or datetime.now(TW_TIMEZONE)
    hour = now_tw.hour
    if 5 <= hour < 10:
        return "早餐吃哪間？"
    if 10 <= hour < 14:
        return "午餐吃哪間？"
    if 14 <= hour < 17:
        return "下午茶吃哪間？"
    if 17 <= hour < 21:
        return "晚餐吃哪間？"
    return "宵夜吃哪間？"


def _normalize_poll_settings(raw):
    data = dict(raw or {})
    return {
        "namedVote": bool(data.get("namedVote", True)),
        "allowNewOptions": bool(data.get("allowNewOptions", True)),
    }


def _normalize_poll_date_slots(raw_slots):
    normalized = []
    seen = set()
    for raw in (raw_slots or []):
        if isinstance(raw, str):
            text = raw.strip()
        else:
            text = str((raw or {}).get("datetime") or "").strip()
        parsed = _parse_iso_datetime(text)
        if not parsed:
            continue
        key = parsed.isoformat()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(key)
    normalized.sort()
    return normalized


def _build_custom_poll_option_payload(raw_items):
    custom_items = []
    seen = set()
    for raw in (raw_items or []):
        title = str((raw or {}).get("title") or "").strip()
        description = str((raw or {}).get("description") or "").strip()
        if not title:
            continue
        key = _location_option_key(title, "")
        if key in seen:
            continue
        seen.add(key)
        custom_items.append({
            "optionKey": key,
            "title": title,
            "address": "",
            "description": description,
            "creator": "Hoja",
            "postUrl": "",
            "googleUrl": "",
            "visitRecord": 0,
            "feeling": "",
            "googleRating": None,
            "googleRatingCount": None,
            "openingHoursText": "",
            "openingHoursRaw": None,
            "openingHoursStructured": None,
            "tags": [],
            "downranked": False,
            "lat": None,
            "lng": None,
            "isCustomOption": True,
        })
    return custom_items


def _active_poll_option_keys(conn, poll_id: str):
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT shop_name, address, location_snapshot
            FROM hoja_poll_options
            WHERE poll_id = %s
              AND is_active = TRUE
            """,
            (poll_id,),
        )
        rows = cursor.fetchall() or []
    keys = []
    for row in rows:
        snapshot = dict(row.get("location_snapshot") or {})
        keys.append(
            _location_option_key(
                snapshot.get("title") or row.get("shop_name"),
                snapshot.get("address") or row.get("address"),
            )
        )
    return [key for key in keys if key]


def _format_poll_deadline_label(deadline_at):
    if not deadline_at:
        return ""
    moment = deadline_at.astimezone(TW_TIMEZONE)
    now = datetime.now(TW_TIMEZONE)
    prefix = f"{moment.month}/{moment.day}"
    if moment.date() == now.date():
        prefix = "今天"
    elif moment.date() == (now + timedelta(days=1)).date():
        prefix = "明天"
    return f"{prefix} {moment:%H:%M}"


def _resolve_notebook_for_poll(conn, current_user_id: str, notebook_id: str, group_id: str = ""):
    # A poll/group URL never grants membership.
    return _resolve_notebook(conn, current_user_id, notebook_id)


def _verified_group_api(current_user_id, group_id):
    api = LineBotApi(_line_bot_access_token())
    if not verify_group_member(api, group_id, current_user_id):
        raise PermissionError("Group membership could not be verified")
    return api


def _record_poll_activity(conn, poll_id: str, actor_user_id: str, action_type: str, payload=None):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO hoja_poll_activity (poll_id, actor_user_id, action_type, payload_json)
            VALUES (%s, %s, %s, %s::jsonb)
            """,
            (poll_id, actor_user_id, action_type, json.dumps(payload or {}, ensure_ascii=False)),
        )


def _table_columns(conn, table_name: str) -> set:
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = %s
            """,
            (table_name,),
        )
        return {row[0] for row in cursor.fetchall()}


def _build_location_id(shop_name: str, address: str, google_url: str = "") -> str:
    raw = "|".join(
        [
            str(shop_name or "").strip().lower(),
            str(address or "").strip().lower(),
            str(google_url or "").strip().lower(),
        ]
    ).encode("utf-8")
    return hashlib.md5(raw).hexdigest()


def _serialize_place_row(row: Mapping) -> dict:
    """Expose the normalized place fields while retaining notebook-local metadata.

    ``hoja_places`` is globally shared, but this function is deliberately fed
    only by the notebook-scoped join below.  That keeps a user's note and visit
    state from another notebook out of the response.
    """
    canonical_data = row.get("canonical_data_json") or {}
    if not isinstance(canonical_data, Mapping):
        canonical_data = {}
    place_id = str(row.get("place_id") or "")

    def canonical_value(*keys, default=None):
        for key in keys:
            value = canonical_data.get(key)
            if value not in (None, ""):
                return value
        return default

    source_url = str(row.get("source_url") or "")
    source_provider = str(row.get("source_provider") or "").lower()
    google_url = canonical_value("googleMapsUri", "google_maps_url", "googleUrl", default="")
    if not google_url and source_provider == "google_maps":
        google_url = source_url
    description = canonical_value("description", "summary", default=row.get("source_summary") or "")
    visit_status = row.get("visit_status") or ""
    return {
        "notebookPlaceId": str(row.get("notebook_place_id") or ""),
        "placeId": place_id,
        # Existing map/card links use locationId.  It aliases the immutable
        # normalized identity until Task 13 replaces legacy detail URLs.
        "locationId": place_id,
        "placeType": str(row.get("place_type") or "unknown"),
        "title": str(row.get("display_name") or ""),
        "address": str(row.get("formatted_address") or ""),
        "lat": row.get("latitude"),
        "lng": row.get("longitude"),
        "canonicalData": dict(canonical_data),
        "userNote": row.get("user_note") or "",
        "visitStatus": visit_status,
        # Backwards-compatible, read-only card fields.  Notebook-private data
        # remains limited to the joined np row; source values are likewise
        # selected only through this notebook's source association.
        "description": description,
        "creator": row.get("source_author") or "",
        "postUrl": source_url,
        "googleUrl": google_url,
        "visitRecord": 1 if visit_status == "visited" else 0,
        "feeling": row.get("user_note") or "",
        "userReview": row.get("user_note") or "",
        "googleRating": canonical_value("rating", "googleRating"),
        "googleRatingCount": canonical_value("userRatingCount", "ratingCount", "googleRatingCount"),
        "openingHoursText": canonical_value("openingHoursText", default=""),
        "openingHoursRaw": canonical_value("openingHoursRaw"),
        "openingHoursStructured": canonical_value("openingHoursStructured"),
        "bookingUrl": canonical_value("bookingUrl", "reservationUrl", default=""),
        "promoSummary": canonical_value("promoSummary", default=""),
        "previewImageUrl": canonical_value("previewImageUrl", default=""),
        "previewImagePath": canonical_value("previewImagePath", default=""),
        "contact": row.get("phone") or "",
        "websiteUrl": row.get("website_url") or "",
        "businessStatus": row.get("business_status") or "",
        "tags": [],
        "downranked": False,
    }


def _fetch_places_for_notebook(conn, notebook_id: str, place_type: str = "all"):
    """Read non-merged normalized places associated with one notebook only."""
    params = [notebook_id]
    type_filter = ""
    if place_type in {"restaurant", "attraction", "hotel"}:
        type_filter = " AND p.place_type = %s"
        params.append(place_type)

    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT p.place_id, np.notebook_place_id, p.place_type,
                   p.display_name, p.formatted_address, p.latitude, p.longitude,
                   p.canonical_data_json, p.phone, p.website_url, p.business_status,
                   np.user_note, np.visit_status,
                   source.original_url AS source_url, source.provider AS source_provider,
                   source.source_author, source.source_summary
            FROM hoja_notebook_places AS np
            JOIN hoja_places AS p ON p.place_id = np.place_id
            LEFT JOIN LATERAL (
                SELECT s.original_url, s.provider, s.source_author, s.source_summary
                FROM hoja_notebook_place_sources AS nps
                JOIN hoja_place_sources AS s ON s.source_id = nps.source_id
                WHERE nps.notebook_place_id = np.notebook_place_id
                ORDER BY s.created_at DESC, s.source_id
                LIMIT 1
            ) AS source ON TRUE
            WHERE np.notebook_id = %s
              AND p.merged_into_place_id IS NULL
            """
            + type_filter
            + " ORDER BY COALESCE(np.sort_order, 2147483647), np.created_at",
            tuple(params),
        )
        return [_serialize_place_row(row) for row in cursor.fetchall()]


def _storage_version_for_notebook(notebook: Mapping) -> int:
    """Return the supported storage version; unknown values remain legacy-safe."""
    raw_version = notebook.get("storage_version")
    if isinstance(raw_version, bool):
        return 1
    if isinstance(raw_version, int):
        return raw_version if raw_version in {1, 2} else 1
    if isinstance(raw_version, str) and raw_version.strip() in {"1", "2"}:
        return int(raw_version.strip())
    return 1


def _normalized_place_read_cutover_ready() -> bool:
    """Require an explicit Task-16 readiness acknowledgement before v2 reads.

    Phase 1 keeps every notebook on storage version 1 and mirrors imports to
    legacy storage.  Operators may set a notebook to version 2 only after the
    Task 14 relationship actions and Task 16 shadow-read checks are deployed,
    then explicitly set ``HOJA_PLACE_READ_CUTOVER_READY=true``.  Unsetting the
    flag or returning the notebook to version 1 is the immediate rollback.
    """
    return os.getenv("HOJA_PLACE_READ_CUTOVER_READY", "false").strip().lower() == "true"


def _fetch_locations_for_notebook(conn, current_user_id: str, notebook: dict, place_type: str = "all"):
    if _storage_version_for_notebook(notebook) == 2:
        if not _normalized_place_read_cutover_ready():
            raise NormalizedPlaceReadUnavailable("normalized_place_cutover_not_ready")
        try:
            return _fetch_places_for_notebook(conn, notebook["notebook_id"], place_type)
        except psycopg2.errors.UndefinedTable as err:
            raise NormalizedPlaceReadUnavailable("normalized_place_schema_unavailable") from err
    return _fetch_legacy_locations_for_notebook(conn, current_user_id, notebook)


def _fetch_legacy_locations_for_notebook(conn, current_user_id: str, notebook: dict):
    table_name = notebook["source_table_name"]
    _ensure_review_table_columns(conn, table_name)
    columns = _table_columns(conn, table_name)
    creator_expr = sql.SQL("NULL::TEXT")
    if "post_author" in columns:
        creator_expr = sql.SQL("NULLIF(BTRIM(post_author), '')")
    elif "creator" in columns:
        creator_expr = sql.SQL("NULLIF(BTRIM(creator), '')")

    post_url_expr = sql.SQL("NULL::TEXT")
    if "post_url" in columns:
        post_url_expr = sql.SQL("NULLIF(BTRIM(post_url), '')")

    gmap_expr = sql.SQL("NULL::TEXT")
    if "gmap_link" in columns:
        gmap_expr = sql.SQL("NULLIF(BTRIM(gmap_link), '')")

    created_at_expr = sql.SQL("NULL::TIMESTAMPTZ")
    created_order_clause = sql.SQL("")
    if "created_at" in columns:
        created_at_expr = sql.SQL("t.created_at")
        created_order_clause = sql.SQL(", t.created_at DESC")

    google_rating_expr = sql.SQL("NULL::DOUBLE PRECISION")
    if "google_rating" in columns:
        google_rating_expr = sql.SQL("t.google_rating")

    google_rating_count_expr = sql.SQL("NULL::INTEGER")
    if "google_rating_count" in columns:
        google_rating_count_expr = sql.SQL("t.google_rating_count")

    opening_hours_text_expr = sql.SQL("NULL::TEXT")
    if "opening_hours_text" in columns:
        opening_hours_text_expr = sql.SQL("NULLIF(BTRIM(t.opening_hours_text), '')")

    opening_hours_raw_expr = sql.SQL("NULL::JSONB")
    if "opening_hours_raw" in columns:
        opening_hours_raw_expr = sql.SQL("t.opening_hours_raw")

    opening_hours_structured_expr = sql.SQL("NULL::JSONB")
    if "opening_hours_structured" in columns:
        opening_hours_structured_expr = sql.SQL("t.opening_hours_structured")

    location_id_expr = sql.SQL("NULL::TEXT")
    if "location_id" in columns:
        location_id_expr = sql.SQL("NULLIF(BTRIM(t.location_id), '')")

    user_review_expr = sql.SQL("NULL::TEXT")
    if "user_review" in columns:
        user_review_expr = sql.SQL("NULLIF(BTRIM(t.user_review), '')")

    google_good_review_expr = sql.SQL("NULL::TEXT")
    if "google_good_review" in columns:
        google_good_review_expr = sql.SQL("NULLIF(BTRIM(t.google_good_review), '')")

    google_bad_review_expr = sql.SQL("NULL::TEXT")
    if "google_bad_review" in columns:
        google_bad_review_expr = sql.SQL("NULLIF(BTRIM(t.google_bad_review), '')")

    booking_url_expr = sql.SQL("NULL::TEXT")
    if "booking_url" in columns:
        booking_url_expr = sql.SQL("NULLIF(BTRIM(t.booking_url), '')")

    promo_summary_expr = sql.SQL("NULL::TEXT")
    if "promo_summary" in columns:
        promo_summary_expr = sql.SQL("NULLIF(BTRIM(t.promo_summary), '')")

    preview_image_url_expr = sql.SQL("NULL::TEXT")
    if "preview_image_url" in columns:
        preview_image_url_expr = sql.SQL("NULLIF(BTRIM(t.preview_image_url), '')")

    preview_image_path_expr = sql.SQL("NULL::TEXT")
    if "preview_image_path" in columns:
        preview_image_path_expr = sql.SQL("NULLIF(BTRIM(t.preview_image_path), '')")

    id_order_clause = sql.SQL("")
    record_id_expr = sql.SQL("NULL::BIGINT")
    if "id" in columns:
        id_order_clause = sql.SQL(", t.id DESC")
        record_id_expr = sql.SQL("t.id")

    vote_count_expr = sql.SQL("0")
    voted_expr = sql.SQL("FALSE")
    query_params = []
    if notebook.get("notebook_type") == "group":
        _ensure_group_votes_table(conn)
        vote_count_expr = sql.SQL(
            "COALESCE((SELECT COUNT(*) FROM hoja_group_votes v WHERE v.group_id = %s AND v.shop_name = t.shop_name AND v.address = COALESCE(NULLIF(BTRIM(t.address), ''), '')), 0)"
        )
        voted_expr = sql.SQL(
            "EXISTS (SELECT 1 FROM hoja_group_votes v2 WHERE v2.group_id = %s AND v2.shop_name = t.shop_name AND v2.address = COALESCE(NULLIF(BTRIM(t.address), ''), '') AND v2.voter_user_id = %s)"
        )
        query_params.extend([notebook.get("owner_group_id") or "", notebook.get("owner_group_id") or "", current_user_id])

    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        query = sql.SQL(
            """
            SELECT DISTINCT ON (t.shop_name, t.address)
                COALESCE({location_id_expr}, md5(lower(COALESCE(BTRIM(t.shop_name), '')) || '|' || lower(COALESCE(BTRIM(t.address), '')) || '|' || lower(COALESCE(BTRIM({gmap_expr}), '')))) AS "locationId",
                CAST(t.latitude AS DOUBLE PRECISION) AS lat,
                CAST(t.longtitude AS DOUBLE PRECISION) AS lng,
                t.shop_name AS title,
                COALESCE(NULLIF(BTRIM(t.address), ''), '') AS address,
                t.conclusion AS description,
                {creator_expr} AS creator,
                {post_url_expr} AS "postUrl",
                {gmap_expr} AS "googleUrl",
                COALESCE(t.visit_record, 0) AS "visitRecord",
                COALESCE(t.feeling, '') AS feeling,
                {vote_count_expr} AS "voteCount",
                {voted_expr} AS "votedByMe",
                {created_at_expr} AS "createdAt",
                {record_id_expr} AS "recordId",
                {google_rating_expr} AS "googleRating",
                {google_rating_count_expr} AS "googleRatingCount",
                {user_review_expr} AS "userReview",
                {google_good_review_expr} AS "googleGoodReview",
                {google_bad_review_expr} AS "googleBadReview",
                {booking_url_expr} AS "bookingUrl",
                {promo_summary_expr} AS "promoSummary",
                {preview_image_url_expr} AS "previewImageUrl",
                {preview_image_path_expr} AS "previewImagePath",
                {opening_hours_text_expr} AS "openingHoursText",
                {opening_hours_raw_expr} AS "openingHoursRaw",
                {opening_hours_structured_expr} AS "openingHoursStructured"
            FROM {} t
            WHERE t.latitude ~ %s
              AND t.longtitude ~ %s
            ORDER BY
                t.shop_name,
                t.address,
                (t.google_rating IS NULL),
                (t.google_rating_count IS NULL)
                {created_order_clause}
                {id_order_clause},
                ({gmap_expr} IS NULL),
                ({post_url_expr} IS NULL)
            """
        ).format(
            sql.Identifier(table_name),
            creator_expr=creator_expr,
            post_url_expr=post_url_expr,
            gmap_expr=gmap_expr,
            vote_count_expr=vote_count_expr,
            voted_expr=voted_expr,
            created_at_expr=created_at_expr,
            record_id_expr=record_id_expr,
            google_rating_expr=google_rating_expr,
            google_rating_count_expr=google_rating_count_expr,
            user_review_expr=user_review_expr,
            google_good_review_expr=google_good_review_expr,
            google_bad_review_expr=google_bad_review_expr,
            booking_url_expr=booking_url_expr,
            promo_summary_expr=promo_summary_expr,
            preview_image_url_expr=preview_image_url_expr,
            preview_image_path_expr=preview_image_path_expr,
            opening_hours_text_expr=opening_hours_text_expr,
            opening_hours_raw_expr=opening_hours_raw_expr,
            opening_hours_structured_expr=opening_hours_structured_expr,
            location_id_expr=location_id_expr,
            created_order_clause=created_order_clause,
            id_order_clause=id_order_clause,
        )
        numeric_pattern = r"^-?[0-9]+(\.[0-9]+)?$"
        cursor.execute(query, tuple(query_params + [numeric_pattern, numeric_pattern]))
        locations = cursor.fetchall()

    tags_map = _load_location_tags_map(conn, notebook.get("notebook_id") or "")
    for item in locations:
        raw_preview = str(item.get("previewImagePath") or "").strip()
        if raw_preview and "/" in raw_preview:
            item["previewImagePath"] = raw_preview.rsplit("/", 1)[-1].strip()
        tags = tags_map.get(_location_option_key(item.get("title"), item.get("address")), [])
        item["tags"] = tags
        item["downranked"] = "__downrank__" in tags
    return locations


def _fetch_location_detail_for_notebook(conn, notebook: dict, location_id: str):
    table_name = notebook["source_table_name"]
    _ensure_review_table_columns(conn, table_name)
    columns = _table_columns(conn, table_name)

    def _expr(column_name: str, fallback: str = "NULL::TEXT"):
        return sql.SQL(f"NULLIF(BTRIM(t.{column_name}), '')") if column_name in columns else sql.SQL(fallback)

    location_id_expr = sql.SQL("NULLIF(BTRIM(t.location_id), '')") if "location_id" in columns else sql.SQL("NULL::TEXT")
    google_rating_expr = sql.SQL("t.google_rating") if "google_rating" in columns else sql.SQL("NULL::DOUBLE PRECISION")
    google_rating_count_expr = sql.SQL("t.google_rating_count") if "google_rating_count" in columns else sql.SQL("NULL::INTEGER")
    opening_hours_raw_expr = sql.SQL("t.opening_hours_raw") if "opening_hours_raw" in columns else sql.SQL("NULL::JSONB")
    opening_hours_structured_expr = sql.SQL("t.opening_hours_structured") if "opening_hours_structured" in columns else sql.SQL("NULL::JSONB")
    detail_json_expr = sql.SQL("t.detail_json") if "detail_json" in columns else sql.SQL("'{}'::jsonb")
    google_summary_expr = sql.SQL("NULL::TEXT")
    if "detail_json" in columns and "google_review" in columns:
        google_summary_expr = sql.SQL(
            "CASE "
            "WHEN NULLIF(BTRIM(COALESCE(t.detail_json->>'google_gemini_summary_source', '')), '') IS NOT NULL "
            "THEN COALESCE(NULLIF(BTRIM(t.detail_json->>'google_gemini_summary'), ''), NULLIF(BTRIM(t.google_review), '')) "
            "ELSE NULL::TEXT END"
        )
    parking_cache_json_expr = sql.SQL("t.parking_cache_json") if "parking_cache_json" in columns else sql.SQL("NULL::JSONB")
    parking_cache_updated_at_expr = sql.SQL("t.parking_cache_updated_at") if "parking_cache_updated_at" in columns else sql.SQL("NULL::TIMESTAMPTZ")

    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            sql.SQL(
                """
                SELECT
                    COALESCE({location_id_expr}, md5(lower(COALESCE(BTRIM(t.shop_name), '')) || '|' || lower(COALESCE(BTRIM(t.address), '')) || '|' || lower(COALESCE(BTRIM(COALESCE(t.gmap_link, '')), '')))) AS "locationId",
                    COALESCE(NULLIF(BTRIM(t.shop_name), ''), '') AS title,
                    COALESCE(NULLIF(BTRIM(t.address), ''), '') AS address,
                    COALESCE(NULLIF(BTRIM(t.conclusion), ''), '') AS description,
                    {user_review_expr} AS "userReview",
                    {recomm_dish_expr} AS "recommendedDish",
                    {promo_summary_expr} AS "promoSummary",
                    {contact_expr} AS contact,
                    {booking_url_expr} AS "bookingUrl",
                    {post_url_expr} AS "postUrl",
                    {creator_expr} AS creator,
                    {preview_image_url_expr} AS "previewImageUrl",
                    {preview_image_path_expr} AS "previewImagePath",
                    {gmap_expr} AS "googleUrl",
                    {google_rating_expr} AS "googleRating",
                    {google_rating_count_expr} AS "googleRatingCount",
                    {google_summary_expr} AS "googleSummary",
                    {opening_hours_text_expr} AS "openingHoursText",
                    {opening_hours_raw_expr} AS "openingHoursRaw",
                    {opening_hours_structured_expr} AS "openingHoursStructured",
                    {detail_json_expr} AS "detailJson",
                    {parking_cache_json_expr} AS "parkingCacheJson",
                    {parking_cache_updated_at_expr} AS "parkingCacheUpdatedAt",
                    CAST(t.latitude AS DOUBLE PRECISION) AS lat,
                    CAST(t.longtitude AS DOUBLE PRECISION) AS lng
                FROM {} t
                WHERE COALESCE(NULLIF(BTRIM(t.location_id), ''), md5(lower(COALESCE(BTRIM(t.shop_name), '')) || '|' || lower(COALESCE(BTRIM(t.address), '')) || '|' || lower(COALESCE(BTRIM(COALESCE(t.gmap_link, '')), '')))) = %s
                ORDER BY (t.google_rating IS NULL), (t.google_rating_count IS NULL) ASC
                LIMIT 1
                """
            ).format(
                sql.Identifier(table_name),
                location_id_expr=location_id_expr,
                user_review_expr=_expr("user_review"),
                recomm_dish_expr=_expr("recomm_dish"),
                promo_summary_expr=_expr("promo_summary"),
                contact_expr=_expr("contact"),
                booking_url_expr=_expr("booking_url"),
                post_url_expr=_expr("post_url"),
                creator_expr=_expr("post_author"),
                preview_image_url_expr=_expr("preview_image_url"),
                preview_image_path_expr=_expr("preview_image_path"),
                gmap_expr=_expr("gmap_link"),
                google_rating_expr=google_rating_expr,
                google_rating_count_expr=google_rating_count_expr,
                google_summary_expr=google_summary_expr,
                opening_hours_text_expr=_expr("opening_hours_text"),
                opening_hours_raw_expr=opening_hours_raw_expr,
                opening_hours_structured_expr=opening_hours_structured_expr,
                detail_json_expr=detail_json_expr,
                parking_cache_json_expr=parking_cache_json_expr,
                parking_cache_updated_at_expr=parking_cache_updated_at_expr,
            ),
            (str(location_id or "").strip(),),
        )
        row = cursor.fetchone()
        if isinstance(row, dict):
            raw_preview = str(row.get("previewImagePath") or "").strip()
            if raw_preview and "/" in raw_preview:
                row["previewImagePath"] = raw_preview.rsplit("/", 1)[-1].strip()
        return row


def _update_location_parking_cache(conn, table_name: str, location_id: str, lots):
    _ensure_review_table_columns(conn, table_name)
    with conn.cursor() as cursor:
        cursor.execute(
            sql.SQL(
                """
                UPDATE {}
                SET parking_cache_json = %s::jsonb,
                    parking_cache_updated_at = NOW()
                WHERE COALESCE(NULLIF(BTRIM(location_id), ''), md5(lower(COALESCE(BTRIM(shop_name), '')) || '|' || lower(COALESCE(BTRIM(address), '')) || '|' || lower(COALESCE(BTRIM(COALESCE(gmap_link, '')), '')))) = %s
                """
            ).format(sql.Identifier(table_name)),
            (json.dumps(lots, ensure_ascii=False), str(location_id or "").strip()),
        )
    conn.commit()


def _refresh_location_parking_cache(conn, notebook: dict, detail: dict, mode: str = "all", radius: int = 500):
    lat = _parse_float(detail.get("lat"), None)
    lng = _parse_float(detail.get("lng"), None)
    if lat is None or lng is None:
        raise ValueError("Restaurant coordinates are unavailable")
    lots = fetch_nearby_parking_lots(lat, lng, radius=radius, mode=mode or "all")
    _update_location_parking_cache(conn, notebook["source_table_name"], detail.get("locationId") or "", lots)
    return {
        "lots": lots,
        "updatedAt": datetime.now(timezone.utc).isoformat(),
    }


def _queue_location_parking_refresh(notebook: dict, detail: dict, mode: str = "all", radius: int = 500):
    notebook_copy = dict(notebook or {})
    detail_copy = dict(detail or {})

    def _runner():
        conn = None
        try:
            conn = _get_db_connection()
            _refresh_location_parking_cache(conn, notebook_copy, detail_copy, mode=mode, radius=radius)
        except Exception as err:
            print(f"[parking-refresh] failed location_id={detail_copy.get('locationId')} err={err}")
        finally:
            if conn is not None:
                conn.close()

    threading.Thread(target=_runner, daemon=True).start()
    return {"refreshing": True}


# --- Google 詳細資料補完 -------------------------------------------------------
# 從搜尋加進來的店家，走和 LINE 連結解析完全相同的路徑：GeoManager.enrich_restaurant_with_google
# （Places API (New) searchText + place details），確保兩種來源的欄位語意一致。
_GEO_MANAGER = None
_GEO_MANAGER_LOCK = threading.Lock()


def _get_geo_manager():
    global _GEO_MANAGER
    if _GEO_MANAGER is not None:
        return _GEO_MANAGER
    with _GEO_MANAGER_LOCK:
        if _GEO_MANAGER is None:
            from myGeo import GeoManager
            _GEO_MANAGER = GeoManager()
    return _GEO_MANAGER


def _clean_google_value(value, fallback=None):
    text = str(value).strip() if value is not None else ""
    return fallback if text.lower() in {"", "unknown", "未知", "不知道", "none", "null"} else text


def _build_google_import_conclusion(rating, good_review, bad_review):
    """Build the restaurant review separately from Google's verbatim/AI summary."""
    rating_text = _clean_google_value(rating)
    good_text = _clean_google_value(good_review)
    bad_text = _clean_google_value(bad_review)
    if not rating_text and not good_text and not bad_text:
        return "Google Maps 店家資訊整理"

    lead = f"Google 評分 {rating_text} 星" if rating_text else "Google Maps 店家資訊"
    observations = []
    if good_text:
        observations.append(f"常見好評提到{good_text[:40]}")
    if bad_text:
        observations.append(f"需要留意{bad_text[:40]}")
    if not observations:
        return f"{lead}，尚無足夠文字評論可供整理。"
    return f"{lead}；{'，'.join(observations)}。"


def _build_google_map_import_updates(
    *, detail: dict, meta: dict, opening_raw, opening_structured, opening_text, source_url: str = "",
):
    """Convert Places details into the same DB fields as recorder's Google Maps import."""
    detail = detail if isinstance(detail, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    updates = {}

    for column, key in (
        ("shop_name", "shop_name"),
        ("address", "google_address"),
        ("latitude", "latitude"),
        ("longtitude", "longitude"),
        ("gmap_link", "gmap_link"),
    ):
        value = _clean_google_value(meta.get(key))
        if value is not None:
            updates[column] = value

    source_url = _clean_google_value(source_url)
    if source_url is not None:
        updates["post_url"] = source_url
    updates["post_author"] = "google_maps"

    rating = _clean_google_value(meta.get("rating"))
    if rating is not None:
        try:
            updates["google_rating"] = float(rating)
        except (TypeError, ValueError):
            pass

    rating_count = detail.get("userRatingCount")
    if rating_count is not None:
        try:
            updates["google_rating_count"] = int(rating_count)
        except (TypeError, ValueError):
            pass

    reservation_info = _clean_google_value(meta.get("reservation_info"))
    updates["contact"] = reservation_info or "不知道"
    updates["google_good_review"] = _clean_google_value(meta.get("good_review")) or ""
    updates["google_bad_review"] = _clean_google_value(meta.get("bad_review")) or ""

    booking_url = _clean_google_value(detail.get("websiteUri"))
    if booking_url is None and reservation_info:
        match = re.search(r"https?://[^\s；]+", reservation_info)
        booking_url = match.group(0).rstrip(".,，。") if match else None
    updates["booking_url"] = booking_url or ""
    updates["promo_summary"] = ""

    google_summary = _clean_google_value(meta.get("google_gemini_summary"))
    updates["conclusion"] = _build_google_import_conclusion(
        meta.get("rating"), meta.get("good_review"), meta.get("bad_review")
    )
    updates["google_review"] = google_summary or ""
    updates["user_review"] = "Google Maps 店家資訊整理"

    normalized_opening_text = _clean_google_value(opening_text)
    updates["opening_hours_text"] = normalized_opening_text or "不知道"

    json_updates = {}
    if isinstance(opening_raw, dict) and opening_raw:
        json_updates["opening_hours_raw"] = opening_raw
    if isinstance(opening_structured, dict) and opening_structured:
        json_updates["opening_hours_structured"] = opening_structured

    json_updates["detail_json"] = {
        "google_gemini_summary": google_summary or "",
        "google_gemini_summary_source": str(meta.get("google_gemini_summary_source") or "").strip(),
        "google_gemini_disclosure": str(meta.get("google_gemini_disclosure") or "").strip(),
        "source_trace": {
            "google": {
                "has_rating": "google_rating" in updates,
                "has_hours": normalized_opening_text is not None,
                "has_booking": bool(booking_url),
            },
            "post": {
                "has_user_review": False,
                "has_recommended_dishes": False,
                "has_promo_summary": False,
            },
        },
        "opening_hours_raw": opening_raw,
        "opening_hours_structured": opening_structured,
    }
    return updates, json_updates


# 按下「＋」時那一筆店家已經確定（OSM 給了精確座標），所以不該再拿店名去模糊搜尋 ——
# 那會讓「滷肉飯」這種通用名稱比對到兩公里外的另一家店。改用 Places API 的
# locationRestriction 把查詢硬限制在該座標的小圓內，先鎖定唯一的 place_id，
# 再用 place_id 取 details，路徑上不存在模糊比對。
GOOGLE_PLACE_LOCK_RADIUS_M = 80.0


def _resolve_google_place_id_at_point(
    name: str, lat: float, lng: float, radius_m: float = GOOGLE_PLACE_LOCK_RADIUS_M, address: str = "",
):
    """在指定座標的小圓內找出對應的 Google place_id；找不到就回 None。"""
    geo = _get_geo_manager()
    lat = float(lat)
    lng = float(lng)
    d_lat = float(radius_m) / 111_000.0
    d_lng = float(radius_m) / max(1e-6, 111_000.0 * math.cos(math.radians(lat)))
    resp = requests.post(
        "https://places.googleapis.com/v1/places:searchText",
        headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": geo.google_maps_api_key,
            "X-Goog-FieldMask": "places.id,places.displayName,places.formattedAddress,places.location,places.primaryType",
        },
        json={
            "textQuery": str(name or "").strip() or "餐廳",
            "languageCode": "zh-TW",
            "regionCode": "TW",
            "maxResultCount": 5,
            # locationRestriction 是硬限制（不同於 locationBias 只是偏好），
            # Google 保證回傳的店家都落在框內。searchText 只支援 rectangle，
            # 所以用一個以該座標為中心、邊長約 2*radius_m 的小矩形。
            "locationRestriction": {
                "rectangle": {
                    "low": {"latitude": lat - d_lat, "longitude": lng - d_lng},
                    "high": {"latitude": lat + d_lat, "longitude": lng + d_lng},
                }
            },
        },
        timeout=10,
    )
    if not resp.ok:
        raise RuntimeError(f"places searchText {resp.status_code}: {resp.text[:200]}")
    places = (resp.json() or {}).get("places") or []
    if not places:
        return None, None
    food_primary_types = {
        "bakery", "bar", "cafe", "cafeteria", "coffee_shop", "confectionery",
        "dessert_shop", "fast_food_restaurant", "food_court", "ice_cream_shop",
        "meal_delivery", "meal_takeaway", "pub", "restaurant",
    }

    def _is_food_place(place):
        primary_type = str(place.get("primaryType") or "").strip().lower()
        return primary_type in food_primary_types or primary_type.endswith("_restaurant")

    places = [place for place in places if _is_food_place(place)]
    if not places:
        return None, None
    # 圓內若有多家，取離座標最近的那家。
    def _dist(place):
        loc = place.get("location") or {}
        plat, plng = loc.get("latitude"), loc.get("longitude")
        if plat is None or plng is None:
            return float("inf")
        return _haversine_km(float(lat), float(lng), float(plat), float(plng))

    normalized_query = re.sub(r"[\W_]+", "", str(name or "").casefold())
    normalized_address = re.sub(r"[\W_]+", "", str(address or "").casefold())

    def _name_score(place):
        candidate_name = ((place.get("displayName") or {}).get("text") or "").strip()
        normalized_candidate = re.sub(r"[\W_]+", "", candidate_name.casefold())
        if not normalized_query or not normalized_candidate:
            return 0.0
        if normalized_query in normalized_candidate or normalized_candidate in normalized_query:
            return 1.0
        return SequenceMatcher(None, normalized_query, normalized_candidate).ratio()

    def _address_score(place):
        candidate_address = str(place.get("formattedAddress") or "").strip()
        normalized_candidate = re.sub(r"[\W_]+", "", candidate_address.casefold())
        if not normalized_address or not normalized_candidate:
            return 0.0
        if normalized_address in normalized_candidate or normalized_candidate in normalized_address:
            return 1.0
        return SequenceMatcher(None, normalized_address, normalized_candidate).ratio()

    accepted = [
        place for place in places
        if _name_score(place) >= 0.45 or _address_score(place) >= 0.55
    ]
    if not accepted:
        return None, None
    best = max(
        accepted,
        key=lambda place: (
            max(_name_score(place), _address_score(place)),
            _name_score(place) + _address_score(place),
            -_dist(place),
        ),
    )
    if _dist(best) > float(radius_m) / 1000.0:
        return None, None
    return str(best.get("id") or "").strip() or None, ((best.get("displayName") or {}).get("text") or "").strip()


def _enrich_location_with_google(
    conn, table_name: str, location_id: str, shop_name: str, address: str,
    expect_lat=None, expect_lng=None, notebook_id: str = "", source_url: str = "",
):
    """用 Google 的店家資訊補完一筆剛加入的餐廳，回傳實際寫入的欄位名稱。"""
    expect_lat = _parse_float(expect_lat, None)
    expect_lng = _parse_float(expect_lng, None)
    if expect_lat is None or expect_lng is None:
        raise ValueError("coordinates are required to lock the google place")

    place_id, matched_name = _resolve_google_place_id_at_point(
        shop_name, expect_lat, expect_lng, address=address
    )
    if not place_id:
        raise ValueError(
            f"no google place within {GOOGLE_PLACE_LOCK_RADIUS_M:.0f}m of ({expect_lat}, {expect_lng})"
        )

    geo = _get_geo_manager()
    detail = geo._places_new_details(place_id)
    # 與 LINE 連結解析共用同一個 detail -> 欄位的轉換，確保兩種來源語意一致。
    meta = geo._result_from_places_detail(detail) or {}
    opening_raw, opening_structured, opening_text = geo._normalize_opening_hours_detail(detail)

    updates, json_updates = _build_google_map_import_updates(
        detail=detail,
        meta=meta,
        opening_raw=opening_raw,
        opening_structured=opening_structured,
        opening_text=opening_text,
        source_url=source_url,
    )

    if not updates and not json_updates:
        return []

    assignments = [sql.SQL("{} = %s").format(sql.Identifier(col)) for col in updates]
    for column in json_updates:
        if column == "detail_json":
            assignments.append(
                sql.SQL("{} = COALESCE({}, '{{}}'::jsonb) || %s::jsonb").format(
                    sql.Identifier(column), sql.Identifier(column)
                )
            )
        else:
            assignments.append(sql.SQL("{} = %s::jsonb").format(sql.Identifier(column)))
    params = (
        list(updates.values())
        + [json.dumps(value, ensure_ascii=False) for value in json_updates.values()]
        + [str(location_id or "").strip()]
    )

    with conn.cursor() as cursor:
        cursor.execute(
            sql.SQL("UPDATE {} SET {} WHERE location_id = %s").format(
                sql.Identifier(table_name), sql.SQL(", ").join(assignments)
            ),
            params,
        )
    conn.commit()

    # 標籤表以 (notebook_id, shop_name, address) 為主鍵，店名/地址被 Google 修正後要跟著搬，
    # 否則原本寫進去的標籤就查不到了。
    new_name = updates.get("shop_name", shop_name)
    new_address = updates.get("address", address)
    if notebook_id and (new_name != shop_name or new_address != address):
        try:
            _sync_master_tags(conn)
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute("SELECT tag_name FROM hoja_search_tags WHERE active = TRUE ORDER BY sort_order ASC")
                all_tags = [str(r.get("tag_name") or "").strip() for r in (cursor.fetchall() or []) if str(r.get("tag_name") or "").strip()]
            matched = _extract_tags_from_text(f"{new_name} {updates.get('conclusion', '')}", all_tags)
            _upsert_location_tags(conn, notebook_id, new_name, new_address, matched)
            with conn.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM hoja_location_tags WHERE notebook_id = %s AND shop_name = %s AND address = %s",
                    (notebook_id, shop_name, address),
                )
            conn.commit()
        except Exception as err:
            print(f"[google-enrich] tag migration failed location_id={location_id}: {err}")

    return list(updates.keys()) + list(json_updates.keys())


def _queue_google_enrichment(
    table_name: str, location_id: str, shop_name: str, address: str,
    expect_lat=None, expect_lng=None, notebook_id: str = "", source_url: str = "",
):
    """在背景補完，避免使用者按下「＋」後要等 Places API 來回數秒。"""

    def _runner():
        conn = None
        try:
            conn = _get_db_connection()
            written = _enrich_location_with_google(
                conn, table_name, location_id, shop_name, address,
                expect_lat=expect_lat, expect_lng=expect_lng, notebook_id=notebook_id,
                source_url=source_url,
            )
            print(f"[google-enrich] ok location_id={location_id} shop={shop_name} fields={written}")
        except Exception as err:
            print(f"[google-enrich] failed location_id={location_id} shop={shop_name} err={type(err).__name__}: {err}")
        finally:
            if conn is not None:
                conn.close()

    threading.Thread(target=_runner, daemon=True).start()


@app.route("/health/places-key")
def health_places_key():
    """回報伺服器端這支 key 能不能實際呼叫 Places API（不回傳 key 本身）。"""
    status = _google_maps_key_status()
    try:
        geo = _get_geo_manager()
        status["geo_key_source"] = geo.google_maps_api_key_source
        # 用座標鎖定的同一條路徑探測（鼎泰豐信義店）
        place_id, matched_name = _resolve_google_place_id_at_point("鼎泰豐", 25.03348, 121.52967)
        detail = geo._places_new_details(place_id) if place_id else {}
        probe = geo._result_from_places_detail(detail) or {}
        _, opening_structured, _ = geo._normalize_opening_hours_detail(detail)
        status["places_probe"] = {
            "place_id_locked": bool(place_id),
            "matched_shop_name": probe.get("shop_name"),
            "rating": probe.get("rating"),
            "rating_count": detail.get("userRatingCount"),
            "has_opening_hours": bool(opening_structured),
            "usable": bool(place_id) and _clean_google_value(probe.get("rating")) is not None,
        }
    except Exception as err:
        status["places_probe"] = {"usable": False, "error": f"{type(err).__name__}: {err}"}
    return jsonify(status)


def _shop_id(line_user_id: str, shop_name: str, address: str) -> str:
    raw = f"{line_user_id}|{shop_name}|{address}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _app_path(path: str) -> str:
    """Prefix an app-relative path ("/u/...") with the mount point nginx reported."""
    root = request.script_root if has_request_context() else ""
    return f"{root}{path}"


def _strip_app_prefix(path: str) -> str:
    """Turn a path that already carries the mount point back into an app-relative one."""
    root = request.script_root if has_request_context() else ""
    if root and (path == root or path.startswith(f"{root}/") or path.startswith(f"{root}?")):
        return path[len(root):] or "/"
    return path


def _build_restaurant_detail_url(line_user_id: str, location_id: str, notebook_id: str = "", chat_context: str = "", chat_group_id: str = "") -> str:
    path = _app_path(f"/u/{line_user_id}/restaurants/{quote(str(location_id or '').strip(), safe='')}")
    query = {}
    if notebook_id:
        query["notebook_id"] = str(notebook_id).strip()
    if chat_context:
        query["chat_context"] = str(chat_context).strip()
    if chat_group_id:
        query["chat_group_id"] = str(chat_group_id).strip()
    return f"{path}?{urlencode(query)}" if query else path


def _build_restaurant_parking_url(line_user_id: str, location_id: str, notebook_id: str = "", chat_context: str = "", chat_group_id: str = "") -> str:
    path = _app_path(f"/u/{line_user_id}/restaurants/{quote(str(location_id or '').strip(), safe='')}/parking")
    query = {}
    if notebook_id:
        query["notebook_id"] = str(notebook_id).strip()
    if chat_context:
        query["chat_context"] = str(chat_context).strip()
    if chat_group_id:
        query["chat_group_id"] = str(chat_group_id).strip()
    return f"{path}?{urlencode(query)}" if query else path


def _normalize_max_distance_km(raw_value):
    if raw_value is None:
        return None
    if isinstance(raw_value, str):
        value = raw_value.strip().lower()
        if value in {"", "all", "全部"}:
            return None
    try:
        value = float(raw_value)
    except (TypeError, ValueError):
        raise ValueError("max_distance_km must be one of 2.5/5/10/15/20/50 or 'all'")

    if value not in ALLOWED_MAX_DISTANCE_KM:
        raise ValueError("max_distance_km must be one of 2.5/5/10/15/20/50 or 'all'")
    return value


def _get_or_create_user_preferences(conn, line_user_id: str):
    _ensure_user_preferences_table(conn)
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT line_user_id, account_name, account_password, review_table_name,
                   concern_points, max_distance_km, google_refresh_token, google_sheet_id,
                   last_center_lat, last_center_lng
            FROM hoja_user_preferences
            WHERE line_user_id = %s
            """,
            (line_user_id,),
        )
        row = cursor.fetchone()
        if row:
            if not row.get("review_table_name"):
                with conn.cursor() as update_cursor:
                    update_cursor.execute(
                        """
                        UPDATE hoja_user_preferences
                        SET review_table_name = %s, updated_at = NOW()
                        WHERE line_user_id = %s
                        """,
                        (line_user_id, line_user_id),
                    )
                conn.commit()
                row["review_table_name"] = line_user_id
            return row

    with conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO hoja_user_preferences (
                line_user_id, review_table_name, max_distance_km, created_at, updated_at
            )
            VALUES (%s, %s, %s, NOW(), NOW())
            ON CONFLICT (line_user_id) DO NOTHING
            """,
            (line_user_id, line_user_id, DEFAULT_MAX_DISTANCE_KM),
        )
    conn.commit()

    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT line_user_id, account_name, account_password, review_table_name,
                   concern_points, max_distance_km, google_refresh_token, google_sheet_id,
                   last_center_lat, last_center_lng
            FROM hoja_user_preferences
            WHERE line_user_id = %s
            """,
            (line_user_id,),
        )
        return cursor.fetchone()


def _external_base_url() -> str:
    # ProxyFix 已經套用 X-Forwarded-Proto／Host／Prefix，url_root 會包含掛載前綴
    return request.url_root.rstrip("/")


def _line_login_redirect_uri() -> str:
    configured = os.getenv("LINE_LOGIN_REDIRECT_URI", "").strip()
    if configured:
        return configured
    return f"{_external_base_url()}/u/redirect/callback"


def _line_login_channel_id() -> str:
    return (os.getenv("LINE_LOGIN_CHANNEL_ID") or os.getenv("LINE_CHANNEL_ID") or "").strip()


def _line_login_channel_secret() -> str:
    return (os.getenv("LINE_LOGIN_CHANNEL_SECRET") or os.getenv("LINE_CHANNEL_SECRET") or "").strip()


def _line_bot_access_token() -> str:
    return (os.getenv("LINE_CHANNEL_ACCESS_TOKEN") or "").strip()


def _google_client_id() -> str:
    return (os.getenv("GOOGLE_OAUTH_CLIENT_ID") or "").strip()


def _google_client_secret() -> str:
    return (os.getenv("GOOGLE_OAUTH_CLIENT_SECRET") or "").strip()


def _google_oauth_redirect_uri() -> str:
    configured = (os.getenv("GOOGLE_OAUTH_REDIRECT_URI") or "").strip()
    if configured:
        return configured
    return f"{_external_base_url()}/u/google/callback"


def _google_auth_url(state: str) -> str:
    params = {
        "response_type": "code",
        "client_id": _google_client_id(),
        "redirect_uri": _google_oauth_redirect_uri(),
        "scope": "https://www.googleapis.com/auth/spreadsheets",
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    return f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"


def _google_exchange_code_for_tokens(code: str) -> dict:
    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": code,
            "client_id": _google_client_id(),
            "client_secret": _google_client_secret(),
            "redirect_uri": _google_oauth_redirect_uri(),
            "grant_type": "authorization_code",
        },
        timeout=20,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Google token exchange failed: {resp.text[:300]}")
    return resp.json() or {}


def _google_access_token_from_refresh_token(refresh_token: str) -> str:
    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": _google_client_id(),
            "client_secret": _google_client_secret(),
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=20,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Google refresh failed: {resp.text[:300]}")
    token = (resp.json() or {}).get("access_token") or ""
    if not token:
        raise RuntimeError("Google refresh missing access token")
    return token


def _fetch_line_display_name(line_user_id: str) -> str:
    token = _line_bot_access_token()
    if not token or not _is_valid_user_id(line_user_id):
        return ""
    try:
        resp = requests.get(
            f"https://api.line.me/v2/bot/profile/{line_user_id}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=8,
        )
        if resp.status_code != 200:
            return ""
        payload = resp.json() or {}
        return str(payload.get("displayName") or "").strip()
    except Exception:
        return ""


def _mask_secret(value: str, keep: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= keep:
        return "*" * len(value)
    return f"{'*' * (len(value) - keep)}{value[-keep:]}"


def _build_user_map_url(
    line_user_id: str,
    lat: float | None = None,
    lng: float | None = None,
    notebook_id: str | None = None,
    via: str | None = None,
    chat_context: str | None = None,
    chat_group_id: str | None = None,
    focus_title: str = "",
    focus_address: str = "",
) -> str:
    query_obj = {}
    if lat is not None and lng is not None:
        query_obj["lat"] = lat
        query_obj["lng"] = lng
    if notebook_id and _is_valid_notebook_id(notebook_id):
        query_obj["notebook_id"] = notebook_id
    if via:
        query_obj["via"] = str(via)
    scope, group_id = _normalize_chat_context(chat_context or "", chat_group_id or "")
    if scope == "group":
        query_obj["chat_context"] = "group"
        query_obj["chat_group_id"] = group_id
    elif chat_context:
        query_obj["chat_context"] = "user"
    if focus_title:
        query_obj["focus_title"] = focus_title
        query_obj["focus_address"] = focus_address
    query = urlencode(query_obj)
    return _app_path(f"/u/{line_user_id}?{query}" if query else f"/u/{line_user_id}")


def _is_safe_next_path(next_path: str) -> bool:
    text = str(next_path or "").strip()
    return bool(
        text.startswith("/")
        and not text.startswith("//")
        and "\\" not in text
        and all(ord(ch) > 0x20 for ch in text)
    )


def _next_redirect_target(next_path: str) -> str:
    """Where a validated `next` goes after login.

    App pages live under the mount prefix; the MCP OAuth consent page
    (/oauth/consent) is served at the site root by the hoja-mcp service,
    so it must not gain the /platform/foodiedog prefix.
    """
    if next_path == "/oauth/consent" or next_path.startswith("/oauth/consent?"):
        return next_path
    return _app_path(next_path)


LINE_OAUTH_STATE_MAX_AGE = 600


def _line_oauth_state_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(app.secret_key, salt="hoja-line-oauth-state")


def _build_line_oauth_state(payload: dict, nonce: str | None = None) -> str:
    """Server-signed OAuth state carrying the flow context.

    The signature only proves this server minted the state; it does
    NOT prove the callback comes from the browser that started the
    login. Browser binding comes from the nonce: the caller stores
    the same nonce in the session cookie and the callback requires
    both the signature and a matching session nonce (login-CSRF
    protection, per LINE Login guidance). The signed payload safely
    carries `next` etc. and expires after LINE_OAUTH_STATE_MAX_AGE.
    """
    return _line_oauth_state_serializer().dumps(
        {"nonce": nonce or secrets.token_urlsafe(16), **payload}
    )


def _line_oauth_restart_page(next_path: str = "") -> tuple[str, int]:
    """Friendly dead-end when the login session cookie was lost.

    Never completes the login in this state; instead offer to restart
    the flow (preserving a validated `next`) and suggest an external
    browser if an embedded browser keeps dropping the cookie.
    """
    restart = "/u/redirect"
    if _is_safe_next_path(next_path):
        restart = f"/u/redirect?{urlencode({'next': next_path})}"
    html = (
        "<!doctype html><html lang=\"zh-Hant\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>登入狀態遺失</title></head><body>"
        "<h1>登入狀態遺失</h1>"
        "<p>這次 LINE 登入無法確認是從同一個瀏覽器發起的，"
        "為了帳號安全，我們沒有完成登入。請重新開始一次。</p>"
        f"<p><a href=\"{xml_escape(restart, quote=True)}\">重新登入</a></p>"
        "<p>如果你是在 app 的內嵌瀏覽器裡反覆遇到這個畫面，"
        "請改用外部瀏覽器（例如 Safari 或 Chrome）開啟後再試一次。</p>"
        "</body></html>"
    )
    return html, 400


def _parse_line_oauth_state(state: str) -> dict | None:
    try:
        payload = _line_oauth_state_serializer().loads(state, max_age=LINE_OAUTH_STATE_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    return payload if isinstance(payload, dict) and payload.get("nonce") else None


def _google_maps_api_key() -> str:
    maps_key = (os.getenv("GOOGLE_MAPS_API_KEY") or "").strip()
    if maps_key and not maps_key.startswith("REPLACE_WITH_"):
        return maps_key
    fallback = (os.getenv("GOOGLE_API_KEY") or "").strip()
    if fallback and not fallback.startswith("REPLACE_WITH_"):
        return fallback
    return ""


def _mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return f"{key[:6]}...{key[-4:]}"


def _google_maps_key_status() -> dict:
    maps_raw = (os.getenv("GOOGLE_MAPS_API_KEY") or "").strip()
    api_raw = (os.getenv("GOOGLE_API_KEY") or "").strip()
    resolved = _google_maps_api_key()
    if maps_raw and not maps_raw.startswith("REPLACE_WITH_"):
        source = "GOOGLE_MAPS_API_KEY"
    elif api_raw and not api_raw.startswith("REPLACE_WITH_"):
        source = "GOOGLE_API_KEY"
    else:
        source = "none"
    return {
        "source": source,
        "resolved": bool(resolved),
        "resolved_masked": _mask_key(resolved),
        "google_maps_api_key_is_placeholder": maps_raw.startswith("REPLACE_WITH_"),
        "google_api_key_is_placeholder": api_raw.startswith("REPLACE_WITH_"),
    }


def _export_token_serializer() -> URLSafeSerializer:
    salt = (os.getenv("CSV_EXPORT_TOKEN_SALT") or "hoja-csv-export").strip() or "hoja-csv-export"
    return URLSafeSerializer(app.secret_key, salt=salt)


def _build_csv_export_token(payload: dict) -> str:
    return _export_token_serializer().dumps(payload)


def _parse_csv_export_token(token: str) -> dict | None:
    try:
        return _export_token_serializer().loads(token)
    except BadSignature:
        return None


def _serialize_poll_location(location: dict) -> dict:
    item = dict(location or {})
    return {
        "optionKey": _location_option_key(item.get("title"), item.get("address")),
        "title": item.get("title") or "",
        "address": item.get("address") or "",
        "description": item.get("description") or "",
        "creator": item.get("creator") or "",
        "postUrl": item.get("postUrl") or "",
        "googleUrl": item.get("googleUrl") or "",
        "visitRecord": int(item.get("visitRecord") or 0),
        "feeling": item.get("feeling") or "",
        "googleRating": item.get("googleRating"),
        "googleRatingCount": item.get("googleRatingCount"),
        "openingHoursText": item.get("openingHoursText") or "",
        "openingHoursRaw": item.get("openingHoursRaw"),
        "openingHoursStructured": item.get("openingHoursStructured"),
        "tags": item.get("tags") or [],
        "downranked": bool(item.get("downranked")),
        "lat": item.get("lat"),
        "lng": item.get("lng"),
    }


def _sync_poll_status(conn, poll_id: str):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            UPDATE hoja_polls
            SET status = 'closed',
                closed_at = COALESCE(closed_at, NOW()),
                updated_at = NOW()
            WHERE poll_id = %s
              AND status = 'open'
              AND deadline_at <= NOW()
            """,
            (poll_id,),
        )
    conn.commit()


def _find_active_poll(conn, notebook_id: str, group_id: str):
    _ensure_poll_tables(conn)
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT poll_id, group_id, notebook_id, title, status, deadline_at, created_by, created_at, updated_at, closed_at, settings_json, date_slots_json
            FROM hoja_polls
            WHERE notebook_id = %s
              AND group_id = %s
              AND status = 'open'
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (notebook_id, group_id),
        )
        poll = cursor.fetchone()
    if poll:
        _sync_poll_status(conn, poll["poll_id"])
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT poll_id, group_id, notebook_id, title, status, deadline_at, created_by, created_at, updated_at, closed_at, settings_json, date_slots_json
                FROM hoja_polls
                WHERE poll_id = %s
                """,
                (poll["poll_id"],),
            )
            poll = cursor.fetchone()
        if poll and poll.get("status") != "open":
            return None
    return poll


def _list_polls_for_notebook(conn, notebook_id: str, group_id: str):
    _ensure_poll_tables(conn)
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT poll_id
            FROM hoja_polls
            WHERE notebook_id = %s
              AND group_id = %s
              AND status = 'open'
            """,
            (notebook_id, group_id),
        )
        open_rows = cursor.fetchall() or []
    for row in open_rows:
        if row.get("poll_id"):
            _sync_poll_status(conn, row["poll_id"])
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT poll_id, group_id, notebook_id, title, status, deadline_at, created_by, created_at, updated_at, closed_at, settings_json, date_slots_json
            FROM hoja_polls
            WHERE notebook_id = %s
              AND group_id = %s
            ORDER BY
              CASE WHEN status = 'open' THEN 0 ELSE 1 END,
              COALESCE(closed_at, deadline_at, updated_at, created_at) DESC,
              created_at DESC
            """,
            (notebook_id, group_id),
        )
        return cursor.fetchall() or []


def _load_poll(conn, poll_id: str):
    _ensure_poll_tables(conn)
    _sync_poll_status(conn, poll_id)
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT poll_id, group_id, notebook_id, title, status, deadline_at, created_by, created_at, updated_at, closed_at, settings_json, date_slots_json
            FROM hoja_polls
            WHERE poll_id = %s
            """,
            (poll_id,),
        )
        return cursor.fetchone()


def _display_name_map_for_users(conn, user_ids):
    ids = [str(user_id or "").strip() for user_id in (user_ids or []) if str(user_id or "").strip()]
    if not ids:
        return {}
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT line_user_id, account_name
            FROM hoja_user_preferences
            WHERE line_user_id = ANY(%s)
            """,
            (ids,),
        )
        rows = cursor.fetchall() or []
    name_map = {}
    for row in rows:
        user_id = str(row.get("line_user_id") or "").strip()
        account_name = str(row.get("account_name") or "").strip()
        if user_id:
            name_map[user_id] = account_name or f"匿名用戶 {user_id[-6:]}"
    for user_id in ids:
        if user_id not in name_map:
            fetched = _fetch_line_display_name(user_id)
            name_map[user_id] = fetched or f"匿名用戶 {user_id[-6:]}"
    return name_map


def _build_poll_payload(conn, poll: dict, current_user_id: str):
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT
                o.poll_option_id,
                o.shop_name,
                o.address,
                o.location_snapshot,
                o.is_active,
                o.created_by,
                o.created_at,
                o.updated_at,
                o.removed_by,
                o.removed_at,
                COALESCE(COUNT(v.id), 0) AS vote_count,
                BOOL_OR(v.line_user_id = %s) AS voted_by_me
            FROM hoja_poll_options o
            LEFT JOIN hoja_poll_votes v ON v.poll_option_id = o.poll_option_id
            WHERE o.poll_id = %s
            GROUP BY o.poll_option_id
            ORDER BY vote_count DESC, o.is_active DESC, o.created_at ASC, o.poll_option_id ASC
            """,
            (current_user_id, poll["poll_id"]),
        )
        option_rows = cursor.fetchall() or []
        cursor.execute(
            """
            SELECT COUNT(DISTINCT line_user_id) AS voted_users
            FROM hoja_poll_votes
            WHERE poll_id = %s
            """,
            (poll["poll_id"],),
        )
        voted_users_row = cursor.fetchone() or {"voted_users": 0}
        cursor.execute(
            """
            SELECT poll_option_id, date_slot
            FROM hoja_poll_votes
            WHERE poll_id = %s AND line_user_id = %s
            LIMIT 1
            """,
            (poll["poll_id"], current_user_id),
        )
        my_vote_row = cursor.fetchone()
        cursor.execute(
            """
            SELECT v.poll_option_id, v.line_user_id, v.date_slot
            FROM hoja_poll_votes v
            WHERE v.poll_id = %s
            ORDER BY v.voted_at ASC
            """,
            (poll["poll_id"],),
        )
        vote_name_rows = cursor.fetchall() or []
        cursor.execute(
            """
            SELECT date_slot, COUNT(*) AS vote_count
            FROM hoja_poll_votes
            WHERE poll_id = %s
              AND date_slot IS NOT NULL
            GROUP BY date_slot
            ORDER BY date_slot ASC
            """,
            (poll["poll_id"],),
        )
        date_count_rows = cursor.fetchall() or []

    name_map = _display_name_map_for_users(conn, [row.get("line_user_id") for row in vote_name_rows])
    voters_by_option = {}
    voters_by_date = {}
    for row in vote_name_rows:
        option_id = int(row.get("poll_option_id") or 0)
        user_id = str(row.get("line_user_id") or "").strip()
        display_name = name_map.get(user_id) or f"匿名用戶 {user_id[-6:]}"
        if option_id and user_id:
            voters_by_option.setdefault(option_id, []).append({
                "lineUserId": user_id,
                "displayName": display_name,
            })
        slot = row.get("date_slot")
        if slot and user_id:
            slot_key = slot.isoformat() if hasattr(slot, "isoformat") else str(slot)
            voters_by_date.setdefault(slot_key, []).append({
                "lineUserId": user_id,
                "displayName": display_name,
            })

    options = []
    top_option = None
    active_count = 0
    for row in option_rows:
        option_id = int(row["poll_option_id"])
        snapshot = dict(row.get("location_snapshot") or {})
        option = {
            "pollOptionId": option_id,
            "optionKey": _location_option_key(row.get("shop_name"), row.get("address")),
            "shopName": row.get("shop_name") or "",
            "address": row.get("address") or "",
            "isActive": bool(row.get("is_active")),
            "voteCount": int(row.get("vote_count") or 0),
            "votedByMe": bool(row.get("voted_by_me")),
            "voters": voters_by_option.get(option_id, []),
            "location": snapshot,
        }
        if option["isActive"]:
            active_count += 1
        if top_option is None and option["isActive"]:
            top_option = option
        options.append(option)

    settings = _normalize_poll_settings(poll.get("settings_json") or {})
    date_slots = _normalize_poll_date_slots(poll.get("date_slots_json") or [])
    date_count_map = {}
    for row in date_count_rows:
        slot = row.get("date_slot")
        if not slot:
            continue
        slot_key = slot.isoformat() if hasattr(slot, "isoformat") else str(slot)
        date_count_map[slot_key] = int(row.get("vote_count") or 0)
    date_options = [
        {
            "dateSlot": slot,
            "voteCount": date_count_map.get(slot, 0),
            "voters": voters_by_date.get(slot, []),
            "votedByMe": bool(my_vote_row and my_vote_row.get("date_slot") and (my_vote_row.get("date_slot").isoformat() if hasattr(my_vote_row.get("date_slot"), "isoformat") else str(my_vote_row.get("date_slot"))) == slot),
        }
        for slot in date_slots
    ]

    return {
        "pollId": poll["poll_id"],
        "groupId": poll["group_id"],
        "notebookId": poll["notebook_id"],
        "title": poll["title"],
        "status": poll["status"],
        "deadlineAt": poll["deadline_at"].isoformat() if poll.get("deadline_at") else "",
        "deadlineLabel": _format_poll_deadline_label(poll.get("deadline_at")),
        "createdBy": poll.get("created_by") or "",
        "createdAt": poll["created_at"].isoformat() if poll.get("created_at") else "",
        "updatedAt": poll["updated_at"].isoformat() if poll.get("updated_at") else "",
        "closedAt": poll["closed_at"].isoformat() if poll.get("closed_at") else "",
        "settings": settings,
        "dateSlots": date_slots,
        "dateOptions": date_options,
        "options": options,
        "activeOptionCount": active_count,
        "votedUsers": int(voted_users_row.get("voted_users") or 0),
        "myVoteOptionId": int(my_vote_row["poll_option_id"]) if my_vote_row and my_vote_row.get("poll_option_id") is not None else None,
        "myVoteDateSlot": (my_vote_row.get("date_slot").isoformat() if my_vote_row and my_vote_row.get("date_slot") is not None else None),
        "topOption": top_option,
    }


@app.route("/api/docs/internal", methods=["POST"])
def create_markdown_doc_internal():
    secret = str(os.getenv("HOJA_DOC_API_SECRET") or "").strip()
    timestamp = str(request.headers.get("X-Hoja-Timestamp") or "")
    supplied_signature = str(request.headers.get("X-Hoja-Signature") or "")
    body = request.get_data(cache=True)
    try:
        if not timestamp.isascii() or not timestamp.isdigit():
            raise ValueError("timestamp must be ASCII digits")
        timestamp_value = int(timestamp)
    except (TypeError, ValueError):
        return jsonify({"error": "invalid signature"}), 401
    expected_signature = hmac.new(
        secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256
    ).hexdigest() if secret else ""
    if (
        not secret
        or abs(int(time.time()) - timestamp_value) > 300
        or not hmac.compare_digest(expected_signature, supplied_signature)
    ):
        return jsonify({"error": "invalid signature"}), 401

    payload = request.get_json(silent=True) or {}
    markdown_text = str(payload.get("markdown") or "")
    group_id = str(payload.get("group_id") or "").strip()
    actor_user_id = str(payload.get("actor_user_id") or "").strip()
    event_id = str(payload.get("event_id") or "").strip()
    if (
        not markdown_text.strip()
        or len(markdown_text) > 20000
        or not _is_valid_group_id(group_id)
        or not _is_valid_user_id(actor_user_id)
        or not event_id
        or len(event_id) > 128
    ):
        return jsonify({"error": "invalid document payload"}), 400

    conn = None
    try:
        conn = _get_db_connection()
        _ensure_markdown_docs_table(conn)
        with conn.cursor() as cursor:
            doc_id = secrets.token_urlsafe(18)
            cursor.execute(
                """
                INSERT INTO hoja_markdown_docs
                    (doc_id, group_id, owner_user_id, markdown, source_event_id)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (source_event_id) DO NOTHING
                RETURNING doc_id
                """,
                (doc_id, group_id, actor_user_id, markdown_text, event_id),
            )
            row = cursor.fetchone()
            if row:
                doc_id = row[0]
            else:
                cursor.execute("SELECT doc_id FROM hoja_markdown_docs WHERE source_event_id = %s", (event_id,))
                existing = cursor.fetchone()
                if not existing:
                    conn.rollback()
                    return jsonify({"error": "document creation failed"}), 500
                doc_id = existing[0]
        conn.commit()
        return jsonify({"url": f"{HOJA_PUBLIC_BASE_URL}/u/docs/{doc_id}"}), 201
    except Exception as err:
        if conn is not None:
            conn.rollback()
        print(f"Markdown doc creation failed: {type(err).__name__}")
        return jsonify({"error": "document creation failed"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/u/docs/<doc_id>")
def markdown_doc_page(doc_id):
    conn = None
    try:
        conn = _get_db_connection()
        doc = _get_markdown_doc(conn, doc_id)
        if not doc:
            return "文件不存在", 404
        user_id = _current_user_id()
        if str(doc.get("visibility") or "group") != "public" and not user_id:
            return redirect(url_for("line_redirect", next=request.path), code=302)
        can_view, can_edit = _markdown_doc_access(doc, user_id)
        if not can_view:
            return "這份文件只開放給原群組成員查看", 403
        csrf_token = ""
        if can_edit:
            csrf_token = str(session.get("markdown_doc_csrf") or "")
            if not csrf_token:
                csrf_token = secrets.token_urlsafe(24)
                session["markdown_doc_csrf"] = csrf_token
        return render_template(
            "markdown_doc.html",
            doc_id=doc_id,
            markdown_text=str(doc.get("markdown") or ""),
            visibility=str(doc.get("visibility") or "group"),
            revision=int(doc.get("revision") or 1),
            can_edit=can_edit,
            csrf_token=csrf_token,
        )
    finally:
        if conn is not None:
            conn.close()


@app.route("/api/docs/<doc_id>", methods=["GET", "PUT"])
@app.route("/u/api/docs/<doc_id>", methods=["GET", "PUT"])
def markdown_doc_api(doc_id):
    conn = None
    try:
        conn = _get_db_connection()
        doc = _get_markdown_doc(conn, doc_id)
        if not doc:
            return jsonify({"error": "document not found"}), 404
        user_id = _current_user_id()
        can_view, can_edit = _markdown_doc_access(doc, user_id)
        if not can_view:
            return jsonify({"error": "document access denied"}), 403
        if request.method == "GET":
            return jsonify({
                "markdown": str(doc.get("markdown") or ""),
                "visibility": str(doc.get("visibility") or "group"),
                "revision": int(doc.get("revision") or 1),
                "can_edit": can_edit,
            })
        if not can_edit:
            return jsonify({"error": "document editing denied"}), 403
        if not _markdown_doc_csrf_valid():
            return jsonify({"error": "invalid request token"}), 400

        payload = request.get_json(silent=True) or {}
        markdown_text = str(payload.get("markdown") if payload.get("markdown") is not None else doc.get("markdown") or "")
        visibility = str(payload.get("visibility") or doc.get("visibility") or "group")
        try:
            expected_revision = int(payload.get("revision"))
        except (TypeError, ValueError):
            return jsonify({"error": "invalid revision"}), 400
        if len(markdown_text) > 20000 or visibility not in {"group", "public"}:
            return jsonify({"error": "invalid document content"}), 400
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE hoja_markdown_docs
                SET markdown = %s, visibility = %s, revision = revision + 1, updated_at = NOW()
                WHERE doc_id = %s AND revision = %s
                RETURNING revision
                """,
                (markdown_text, visibility, doc_id, expected_revision),
            )
            row = cursor.fetchone()
        if not row:
            conn.rollback()
            return jsonify({"error": "document changed in another session; reload before saving"}), 409
        conn.commit()
        return jsonify({"ok": True, "revision": int(row[0]), "visibility": visibility})
    finally:
        if conn is not None:
            conn.close()


@app.route("/")
def index():
    return jsonify(
        {
            "ok": True,
            "message": "Use /u/redirect for LINE-login redirect.",
        }
    )

@app.get("/u/share-place")
def share_place():
    # LIFF first visits the endpoint with liff.state, then restores ?p= after init.
    token = request.args.get("p", "")
    place = None
    if token and len(token) <= 1000:
        try:
            place = place_share.resolve_token(token)
        except BadSignature:
            pass
    if not place and (token or "liff.state" not in request.args):
        return "分享連結無效，請回到貪吃狗重新分享。", 400
    response = make_response(render_template(
        "share_place.html", place=place, liff_id=os.getenv("FOODIEDOG_SHARE_LIFF_ID"),
        message=place_share.shared_message(place) if place else None,
        fallback=place_share.native_share(place) if place else None,
    ))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.route("/u/booking-preview")
def booking_preview():
    return render_template("booking_preview.html")


_BOOKING_AZURE_VOICES = {
    "agent": "zh-TW-HsiaoChenNeural",
    "clerk": "zh-TW-YunJheNeural",
}
_BOOKING_VOAI_VOICES = {
    "clerk": ("佑希", "聊天"),
}
_booking_azure_cache = OrderedDict()
_booking_voai_cache = OrderedDict()


def _booking_voai_speech(data):
    key = os.getenv("VOAI_API", "").strip()
    if not key:
        return None
    role, text = data.get("role"), data.get("text")
    if role not in _BOOKING_VOAI_VOICES or not isinstance(text, str):
        return None
    text = " ".join(text.split())
    if not 1 <= len(text) <= 240:
        return None
    speaker, style = _BOOKING_VOAI_VOICES[role]
    cache_key = (speaker, style, text)
    private = data.get("private") is True
    if not private and cache_key in _booking_voai_cache:
        _booking_voai_cache.move_to_end(cache_key)
        return Response(_booking_voai_cache[cache_key], mimetype="audio/wav", headers={
            "Cache-Control": "private, no-store", "X-Audio-Provider": "VOAI", "X-Audio-Cache": "HIT",
        })
    try:
        audio = requests.post(
            "https://connect.voai.ai/TTS/Speech",
            json={"version": "Sota+", "text": text, "speaker": speaker, "style": style, "speed": 1},
            headers={"x-api-key": key, "x-output-format": "wav"},
            timeout=(3, 15),
        )
    except requests.RequestException:
        return None
    if not audio.ok or not audio.content.startswith(b"RIFF") or audio.content[8:12] != b"WAVE":
        return None
    filtered = filter_voai_wav(audio.content)
    if not private:
        _booking_voai_cache[cache_key] = filtered
        _booking_voai_cache.move_to_end(cache_key)
        while len(_booking_voai_cache) > 40:
            _booking_voai_cache.popitem(last=False)
    return Response(filtered, mimetype="audio/wav", headers={
        "Cache-Control": "private, no-store", "X-Audio-Provider": "VOAI",
        "X-Audio-Cache": "BYPASS" if private else "MISS",
    })


def _booking_azure_endpoint(region):
    configured = os.getenv("AZURE_SPEECH_ENDPOINT", "").strip()
    if not configured:
        return f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    parsed = urlsplit(configured)
    if (parsed.scheme != "https" or not parsed.hostname
            or not parsed.hostname.endswith(".cognitiveservices.azure.com")
            or parsed.username or parsed.password or parsed.port
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        raise ValueError("AZURE_SPEECH_ENDPOINT must be the resource base URL")
    return f"https://{parsed.hostname}/tts/cognitiveservices/v1"


def _booking_azure_speech(data):
    key = os.getenv("AZURE_SPEECH_KEY", "").strip()
    region = os.getenv("AZURE_SPEECH_REGION", "").strip().lower()
    if not key or not re.fullmatch(r"[a-z0-9-]+", region):
        return None
    role, text = data.get("role"), data.get("text")
    if role not in _BOOKING_AZURE_VOICES or not isinstance(text, str):
        return jsonify(error="invalid speech request"), 400
    text = " ".join(text.split())
    if not 1 <= len(text) <= 240:
        return jsonify(error="invalid speech length"), 400
    voice = _BOOKING_AZURE_VOICES[role]
    cache_key = (region, voice, text)
    private = data.get("private") is True
    if not private and cache_key in _booking_azure_cache:
        _booking_azure_cache.move_to_end(cache_key)
        return Response(_booking_azure_cache[cache_key], mimetype="audio/wav", headers={
            "Cache-Control": "private, no-store", "X-Audio-Provider": "Azure", "X-Audio-Cache": "HIT",
        })
    ssml = (f'<speak version="1.0" xml:lang="zh-TW">'
            f'<voice name="{voice}">{xml_escape(text)}</voice></speak>')
    try:
        audio = requests.post(
            _booking_azure_endpoint(region),
            data=ssml.encode("utf-8"),
            headers={
                "Ocp-Apim-Subscription-Key": key,
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "riff-16khz-16bit-mono-pcm",
                "User-Agent": "FoodieDogBookingPreview",
            },
            timeout=(2, 12),
        )
    except (requests.RequestException, ValueError):
        return jsonify(error="speech unavailable"), 503
    if not audio.ok or not audio.content.startswith(b"RIFF") or audio.content[8:12] != b"WAVE":
        return jsonify(error="speech unavailable"), 503
    if not private:
        _booking_azure_cache[cache_key] = audio.content
        _booking_azure_cache.move_to_end(cache_key)
        while len(_booking_azure_cache) > 40:
            _booking_azure_cache.popitem(last=False)
    return Response(audio.content, mimetype="audio/wav", headers={
        "Cache-Control": "private, no-store",
        "X-Audio-Provider": "Azure",
        "X-Audio-Cache": "BYPASS" if private else "MISS",
    })


@app.post("/u/booking-preview/audio")
def booking_preview_audio():
    if request.content_length is None or request.content_length > 4096:
        return jsonify(error="invalid speech request"), 400
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="invalid speech request"), 400
    if data.get("locale") == "zh-TW":
        if data.get("role") == "clerk":
            voai_response = _booking_voai_speech(data)
            if voai_response is not None:
                return voai_response
        azure_response = _booking_azure_speech(data)
        if azure_response is not None:
            return azure_response
    try:
        audio = requests.post("http://127.0.0.1:8791/speech", json=data, timeout=(0.3, 7))
    except requests.RequestException:
        return jsonify(error="speech unavailable"), 503
    if not audio.ok:
        return jsonify(error="speech unavailable"), audio.status_code
    return Response(audio.content, mimetype="audio/wav", headers={
        "Cache-Control": "private, no-store",
        "X-Audio-Cache": audio.headers.get("X-Audio-Cache", ""),
    })


@app.route("/health/maps-key")
def health_maps_key():
    status = _google_maps_key_status()
    status["hint"] = (
        "If page shows ApiNotActivatedMapError, enable 'Maps JavaScript API' in "
        "Google Cloud project for this key, then verify HTTP referrer includes "
        "https://twtools.xyz/*"
    )
    return jsonify(status)


@app.route("/u/redirect")
def line_redirect():
    lat_raw = request.args.get("lat")
    lng_raw = request.args.get("lng")
    has_query_center = lat_raw is not None and lng_raw is not None
    center_lat = _parse_float(lat_raw, None) if has_query_center else None
    center_lng = _parse_float(lng_raw, None) if has_query_center else None
    if has_query_center and (center_lat is None or center_lng is None):
        has_query_center = False
        center_lat = None
        center_lng = None

    focus_title = request.args.get("focus_title", "").strip()
    focus_address = request.args.get("focus_address", "").strip()
    notebook_id = request.args.get("notebook_id", "")
    if not _is_valid_notebook_id(notebook_id):
        notebook_id = ""
    via = (request.args.get("via") or "").strip().lower()
    chat_context, chat_group_id = _normalize_chat_context(
        request.args.get("chat_context", ""),
        request.args.get("chat_group_id", ""),
    )
    next_path = _strip_app_prefix(request.args.get("next", ""))
    if not _is_safe_next_path(next_path):
        next_path = ""

    user_id = _current_user_id()
    if user_id:
        if not notebook_id:
            conn = None
            try:
                conn = _get_db_connection()
                notebook_id = _get_current_notebook_id_for_user(
                    conn,
                    user_id,
                    chat_context=chat_context,
                    chat_group_id=chat_group_id,
                )
            except Exception as err:
                print(f"Error loading current notebook for {user_id}: {err}")
            finally:
                if conn is not None:
                    conn.close()
        if next_path:
            return redirect(_next_redirect_target(next_path), code=302)
        if has_query_center:
            return redirect(
                _build_user_map_url(
                    user_id,
                    center_lat,
                    center_lng,
                    notebook_id=notebook_id,
                    via="line_location",
                    chat_context=chat_context,
                    chat_group_id=chat_group_id,
                    focus_title=focus_title,
                    focus_address=focus_address,
                ),
                code=302,
            )
        return redirect(
            _build_user_map_url(
                user_id,
                notebook_id=notebook_id,
                chat_context=chat_context,
                chat_group_id=chat_group_id,
                focus_title=focus_title,
                focus_address=focus_address,
            ),
            code=302,
        )

    channel_id = _line_login_channel_id()
    if not channel_id:
        return "LINE_LOGIN_CHANNEL_ID (or LINE_CHANNEL_ID) is not configured", 500

    nonce = secrets.token_urlsafe(16)
    state = _build_line_oauth_state({
        "has_center": has_query_center,
        "via": via,
        "lat": center_lat,
        "lng": center_lng,
        "notebook_id": notebook_id,
        "chat_context": chat_context,
        "chat_group_id": chat_group_id,
        "focus_title": focus_title,
        "focus_address": focus_address,
        "next": next_path,
    }, nonce=nonce)
    session["line_oauth_nonce"] = nonce
    session["line_oauth_state"] = state
    session["line_oauth_has_center"] = has_query_center
    session["line_oauth_via"] = via
    session["line_oauth_lat"] = center_lat
    session["line_oauth_lng"] = center_lng
    session["line_oauth_notebook_id"] = notebook_id
    session["line_oauth_chat_context"] = chat_context
    session["line_oauth_chat_group_id"] = chat_group_id
    session["line_oauth_focus_title"] = focus_title
    session["line_oauth_focus_address"] = focus_address
    session["line_oauth_next"] = next_path

    auth_params = {
        "response_type": "code",
        "client_id": channel_id,
        "redirect_uri": _line_login_redirect_uri(),
        "state": state,
        "scope": "openid profile",
    }
    print(
        "[line-oauth] start "
        f"ip={request.headers.get('X-Forwarded-For', request.remote_addr)} "
        f"ua={request.headers.get('User-Agent', '')[:120]} "
        f"client_id={_mask_secret(channel_id)} "
        f"redirect_uri={_line_login_redirect_uri()}"
    )
    auth_url = f"https://access.line.me/oauth2/v2.1/authorize?{urlencode(auth_params)}"
    return redirect(auth_url, code=302)


@app.route("/u/help-images/<path:filename>")
def hoja_help_image(filename: str):
    safe_name = str(filename or "").strip()
    if safe_name not in ALLOWED_HELP_IMAGE_FILES:
        return jsonify({"error": "Not found"}), 404
    return send_from_directory(HOJA_BOT_IMAGE_DIR, safe_name, mimetype="image/png", max_age=3600)


@app.route("/u/preview-images/<filename>")
def hoja_preview_image(filename: str):
    safe_name = str(filename or "").strip()
    if not safe_name or not _PREVIEW_IMAGE_FILENAME_RE.fullmatch(safe_name):
        return jsonify({"error": "Not found"}), 404
    return send_from_directory(HOJA_PREVIEW_IMAGE_DIR, safe_name, max_age=3600)


@app.route("/u/direct")
def user_direct():
    query = request.query_string.decode("utf-8", "ignore").strip()
    target = url_for("line_redirect")
    if query:
        target = f"{target}?{query}"
    return redirect(target, code=302)


@app.route("/u/redirect/callback")
def line_redirect_callback():
    if request.args.get("error"):
        err = request.args.get("error")
        desc = request.args.get("error_description", "")
        print(
            "[line-oauth] callback-error "
            f"ip={request.headers.get('X-Forwarded-For', request.remote_addr)} "
            f"ua={request.headers.get('User-Agent', '')[:120]} "
            f"error={err} desc={desc}"
        )
        return f"LINE login failed: {err} {desc}", 400

    code = request.args.get("code", "")
    state = request.args.get("state", "")
    expected_state = session.pop("line_oauth_state", "")
    session_nonce = session.pop("line_oauth_nonce", "")
    # Browser binding is mandatory: a valid signature alone does not
    # prove this callback belongs to the browser that started login.
    # Accept only (a) signed state whose nonce matches the session
    # nonce, or (b) a pre-signed-state login whose state exactly
    # matches the session copy. Anything else is refused, never
    # completed.
    oauth_ctx = _parse_line_oauth_state(state)
    if oauth_ctx is not None:
        nonce_ok = bool(session_nonce) and hmac.compare_digest(
            str(oauth_ctx.get("nonce", "")), str(session_nonce)
        )
        if not nonce_ok:
            print(
                "[line-oauth] callback-nonce-mismatch "
                f"session_nonce_set={bool(session_nonce)}"
            )
            return _line_oauth_restart_page(str(oauth_ctx.get("next", "") or ""))
    elif expected_state and hmac.compare_digest(state, expected_state):
        oauth_ctx = {}
    else:
        print(
            "[line-oauth] callback-invalid-state "
            f"expected_set={bool(expected_state)} got={state[:8]}"
        )
        return _line_oauth_restart_page()
    # Stash for the post-login section below.
    session["_line_oauth_ctx"] = oauth_ctx or {}

    if not code:
        print("[line-oauth] callback-missing-code")
        return "Missing authorization code", 400

    channel_id = _line_login_channel_id()
    channel_secret = _line_login_channel_secret()
    if not channel_id or not channel_secret:
        return "LINE login channel credentials are not configured", 500

    token_resp = requests.post(
        "https://api.line.me/oauth2/v2.1/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": _line_login_redirect_uri(),
            "client_id": channel_id,
            "client_secret": channel_secret,
        },
        timeout=15,
    )

    if token_resp.status_code != 200:
        print(
            "[line-oauth] token-exchange-failed "
            f"status={token_resp.status_code} "
            f"redirect_uri={_line_login_redirect_uri()} "
            f"response={token_resp.text[:400]}"
        )
        return (
            "LINE token exchange failed. "
            f"redirect_uri={_line_login_redirect_uri()} "
            f"response={token_resp.text}"
        ), 400

    access_token = token_resp.json().get("access_token", "")
    if not access_token:
        return "LINE token exchange missing access token", 400

    profile_resp = requests.get(
        "https://api.line.me/v2/profile",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )

    if profile_resp.status_code != 200:
        print(
            "[line-oauth] profile-fetch-failed "
            f"status={profile_resp.status_code} "
            f"response={profile_resp.text[:400]}"
        )
        return f"LINE profile fetch failed: {profile_resp.text}", 400

    profile_json = profile_resp.json() or {}
    line_user_id = profile_json.get("userId", "")
    if not _is_valid_user_id(line_user_id):
        return "Invalid LINE user id in profile", 400

    session["line_user_id"] = line_user_id
    session["line_display_name"] = str(profile_json.get("displayName") or "").strip()
    oauth_ctx = session.pop("_line_oauth_ctx", {}) or {}
    has_query_center = bool(oauth_ctx.get("has_center", session.pop("line_oauth_has_center", False)))
    via = str(oauth_ctx.get("via", session.pop("line_oauth_via", "")) or "").strip().lower()
    center_lat = _parse_float(oauth_ctx.get("lat", session.pop("line_oauth_lat", None)), None)
    center_lng = _parse_float(oauth_ctx.get("lng", session.pop("line_oauth_lng", None)), None)
    focus_title = oauth_ctx.get("focus_title", session.pop("line_oauth_focus_title", ""))
    focus_address = oauth_ctx.get("focus_address", session.pop("line_oauth_focus_address", ""))
    notebook_id = oauth_ctx.get("notebook_id", session.pop("line_oauth_notebook_id", ""))
    chat_context, chat_group_id = _normalize_chat_context(
        oauth_ctx.get("chat_context", session.pop("line_oauth_chat_context", "")),
        oauth_ctx.get("chat_group_id", session.pop("line_oauth_chat_group_id", "")),
    )
    if not _is_valid_notebook_id(notebook_id):
        notebook_id = ""
    if not notebook_id:
        conn = None
        try:
            conn = _get_db_connection()
            notebook_id = _get_current_notebook_id_for_user(
                conn,
                line_user_id,
                chat_context=chat_context,
                chat_group_id=chat_group_id,
            )
        except Exception as err:
            print(f"Error loading current notebook after login for {line_user_id}: {err}")
        finally:
            if conn is not None:
                conn.close()
    next_path = oauth_ctx.get("next", session.pop("line_oauth_next", ""))
    if _is_safe_next_path(next_path):
        return redirect(_next_redirect_target(next_path), code=302)

    if has_query_center and center_lat is not None and center_lng is not None:
        return redirect(
            _build_user_map_url(
                line_user_id,
                center_lat,
                center_lng,
                notebook_id=notebook_id,
                via="line_location",
                chat_context=chat_context,
                chat_group_id=chat_group_id,
                focus_title=focus_title,
                focus_address=focus_address,
            ),
            code=302,
        )
    return redirect(
        _build_user_map_url(
            line_user_id,
            notebook_id=notebook_id,
            via=via if via else None,
            chat_context=chat_context,
            chat_group_id=chat_group_id,
            focus_title=focus_title,
            focus_address=focus_address,
        ),
        code=302,
    )


@app.route("/u/<line_user_id>")
def user_map(line_user_id):
    if not _is_valid_user_id(line_user_id):
        return "Invalid LINE user id", 400

    current_user_id = _current_user_id()
    requested_ui = str(request.args.get("ui", "v2") or "v2").strip().lower()
    ui_version = requested_ui if requested_ui in {"v1", "v2"} else "v2"
    template_name = "test_v2.html" if ui_version == "v2" else "test_v1.html"

    lat_arg_raw = request.args.get("lat")
    lng_arg_raw = request.args.get("lng")
    via = (request.args.get("via") or "").strip().lower()
    has_query_center = (lat_arg_raw is not None and lng_arg_raw is not None and via == "line_location")
    center_lat = _parse_float(lat_arg_raw, None) if has_query_center else None
    center_lng = _parse_float(lng_arg_raw, None) if has_query_center else None

    # Require LINE login in browser and force user to their own page.
    if not current_user_id:
        if has_query_center and center_lat is not None and center_lng is not None:
            return redirect(url_for("line_redirect", lat=center_lat, lng=center_lng), code=302)
        return redirect(url_for("line_redirect"), code=302)
    if current_user_id != line_user_id:
        return redirect(HOJA_INTRO_URL, code=302)

    maps_api_key = _google_maps_api_key()
    max_distance_km = DEFAULT_MAX_DISTANCE_KM
    selected_notebook_id = request.args.get("notebook_id", "")
    chat_context, chat_group_id = _normalize_chat_context(
        request.args.get("chat_context", ""),
        request.args.get("chat_group_id", ""),
    )
    entry_mode = "location_link" if has_query_center else "web_direct"
    # 兩種模式都不主動用瀏覽器 GPS，避免覆蓋 location link 或第一筆店家中心。
    should_try_browser_gps = False
    gps_mode = str(request.args.get("gps", "") or "").strip().lower()
    wants_auto_gps = gps_mode in {"1", "true", "yes", "auto"}
    conn = None
    try:
        conn = _get_db_connection()
        pref = _get_or_create_user_preferences(conn, line_user_id) or {}

        if center_lat is None or center_lng is None:
            pref_lat = pref.get("last_center_lat")
            pref_lng = pref.get("last_center_lng")
            if pref_lat is not None and pref_lng is not None:
                center_lat = float(pref_lat)
                center_lng = float(pref_lng)
            else:
                center_lat = DEFAULT_FALLBACK_LAT
                center_lng = DEFAULT_FALLBACK_LNG
                # 只有在沒有 query center（非 location link）且使用者明確要求時才嘗試自動定位，
                # 避免覆蓋 location link 或使用者已存的中心點。
                if wants_auto_gps and not has_query_center:
                    should_try_browser_gps = True

        pref_distance = pref.get("max_distance_km") if pref else None
        max_distance_km = float(pref_distance) if pref_distance is not None else None
        if selected_notebook_id and not _is_valid_notebook_id(selected_notebook_id):
            return "食記不存在或沒有存取權限", 404
        if not selected_notebook_id:
            selected_notebook_id = _get_current_notebook_id_for_user(
                conn,
                line_user_id,
                chat_context=chat_context,
                chat_group_id=chat_group_id,
            )
        resolved = _resolve_notebook(conn, line_user_id, selected_notebook_id)
        if resolved and resolved.get("notebook_id"):
            selected_notebook_id = resolved["notebook_id"]
        else:
            return "食記不存在或沒有存取權限", 404
    except PermissionError:
        return "食記不存在或沒有存取權限", 404
    except Exception as err:
        print(f"Error loading user preferences for {line_user_id}: {err}")
        return "食記暫時無法讀取", 503
    finally:
        if conn is not None:
            conn.close()

    html = render_template(
        template_name,
        line_user_id=line_user_id,
        center_lat=center_lat,
        center_lng=center_lng,
        should_try_browser_gps=should_try_browser_gps,
        maps_api_key=maps_api_key,
        max_distance_km=max_distance_km,
        selected_notebook_id=selected_notebook_id,
        chat_context=chat_context,
        chat_group_id=chat_group_id,
        has_query_center=has_query_center,
        entry_mode=entry_mode,
        ui_version=ui_version,
    )
    resp = make_response(html)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["X-Hoja-UI-Version"] = ui_version
    return resp


@app.route("/u/<line_user_id>/restaurants/<location_id>")
def restaurant_detail(line_user_id, location_id):
    if not _is_valid_user_id(line_user_id):
        return "Invalid LINE user id", 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return redirect(url_for("line_redirect", next=request.full_path.rstrip("?")), code=302)
    if current_user_id != line_user_id:
        return redirect(HOJA_INTRO_URL, code=302)

    notebook_id = request.args.get("notebook_id", "")
    chat_context, chat_group_id = _normalize_chat_context(
        request.args.get("chat_context", ""),
        request.args.get("chat_group_id", ""),
    )

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return "食記不存在或沒有存取權限", 404
        detail = _fetch_location_detail_for_notebook(conn, notebook, location_id)
        if not detail:
            return "Restaurant not found", 404
        detail["recommendedDishList"] = _split_recommended_dishes(detail.get("recommendedDish"))
        detail["contactParts"] = _split_contact(detail.get("contact"))
        detail["aiLabels"] = _ai_labels_from_detail(detail.get("detailJson"))
        detail["openingHoursView"] = _build_opening_hours_view_model(
            detail.get("openingHoursStructured"),
            detail.get("openingHoursText", ""),
        )
        html = render_template(
            "restaurant_detail.html",
            line_user_id=current_user_id,
            notebook=notebook,
            location=detail,
            back_url=_build_user_map_url(
                current_user_id,
                notebook_id=notebook.get("notebook_id") or "",
                chat_context=chat_context,
                chat_group_id=chat_group_id,
            ),
            parking_url=_build_restaurant_parking_url(
                current_user_id,
                detail.get("locationId") or location_id,
                notebook_id=notebook.get("notebook_id") or "",
                chat_context=chat_context,
                chat_group_id=chat_group_id,
            ),
        )
        resp = make_response(html)
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        return resp
    finally:
        if conn is not None:
            conn.close()


@app.route("/u/<line_user_id>/restaurants/<location_id>/parking")
def restaurant_parking(line_user_id, location_id):
    if not _is_valid_user_id(line_user_id):
        return "Invalid LINE user id", 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return redirect(url_for("line_redirect", next=request.full_path.rstrip("?")), code=302)
    if current_user_id != line_user_id:
        return redirect(HOJA_INTRO_URL, code=302)

    notebook_id = request.args.get("notebook_id", "")
    chat_context, chat_group_id = _normalize_chat_context(
        request.args.get("chat_context", ""),
        request.args.get("chat_group_id", ""),
    )

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return "食記不存在或沒有存取權限", 404
        detail = _fetch_location_detail_for_notebook(conn, notebook, location_id)
        if not detail:
            return "Restaurant not found", 404
        html = render_template(
            "restaurant_parking.html",
            line_user_id=current_user_id,
            notebook=notebook,
            location=detail,
            back_url=_build_restaurant_detail_url(
                current_user_id,
                detail.get("locationId") or location_id,
                notebook_id=notebook.get("notebook_id") or "",
                chat_context=chat_context,
                chat_group_id=chat_group_id,
            ),
            refresh_url=url_for(
                "refresh_restaurant_parking",
                line_user_id=current_user_id,
                location_id=detail.get("locationId") or location_id,
                notebook_id=notebook.get("notebook_id") or "",
                chat_context=chat_context,
                chat_group_id=chat_group_id,
            ),
            cache_url=url_for(
                "restaurant_parking_cache",
                line_user_id=current_user_id,
                location_id=detail.get("locationId") or location_id,
                notebook_id=notebook.get("notebook_id") or "",
                chat_context=chat_context,
                chat_group_id=chat_group_id,
            ),
        )
        resp = make_response(html)
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        return resp
    finally:
        if conn is not None:
            conn.close()


@app.route("/u/<line_user_id>/restaurants/<location_id>/parking/refresh", methods=["POST"])
def refresh_restaurant_parking(line_user_id, location_id):
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Invalid LINE user id"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    notebook_id = request.args.get("notebook_id", "")
    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        detail = _fetch_location_detail_for_notebook(conn, notebook, location_id)
        if not detail:
            return jsonify({"error": "Restaurant not found"}), 404
        payload = _queue_location_parking_refresh(notebook, detail, mode="all", radius=500)
        return jsonify({"ok": True, **payload}), 202
    except Exception as err:
        return jsonify({"error": str(err)}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/u/<line_user_id>/restaurants/<location_id>/parking/cache")
def restaurant_parking_cache(line_user_id, location_id):
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Invalid LINE user id"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    notebook_id = request.args.get("notebook_id", "")
    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        detail = _fetch_location_detail_for_notebook(conn, notebook, location_id)
        if not detail:
            return jsonify({"error": "Restaurant not found"}), 404
        return jsonify(
            {
                "ok": True,
                "lots": detail.get("parkingCacheJson") or [],
                "updatedAt": detail.get("parkingCacheUpdatedAt"),
                "locationId": detail.get("locationId") or location_id,
            }
        )
    finally:
        if conn is not None:
            conn.close()


def _request_coordinates():
    """Return (lat, lng) from the query string, or None when missing or out of range."""
    lat = _parse_float(request.args.get("lat"), None)
    lng = _parse_float(request.args.get("lng"), None)
    if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return lat, lng


# LINE 輪播卡上的地點可能還沒收藏，群組裡每個成員也都點同一個連結，
# 所以停車地圖改用座標開；已在使用者食記裡的地點才轉回有快取的原頁面。
@app.route("/u/parking")
def place_parking():
    current_user_id = _current_user_id()
    if not current_user_id:
        return redirect(url_for("line_redirect", next=request.full_path.rstrip("?")), code=302)
    coordinates = _request_coordinates()
    if coordinates is None:
        return "Invalid coordinates", 400
    lat, lng = coordinates

    location_id = str(request.args.get("location_id", "") or "").strip()
    notebook_id = str(request.args.get("notebook_id", "") or "").strip()
    chat_context, chat_group_id = _normalize_chat_context(
        request.args.get("chat_context", ""),
        request.args.get("chat_group_id", ""),
    )
    if location_id:
        conn = None
        try:
            conn = _get_db_connection()
            notebook = _resolve_notebook(conn, current_user_id, notebook_id)
            detail = _fetch_location_detail_for_notebook(conn, notebook, location_id) if notebook else None
        finally:
            if conn is not None:
                conn.close()
        if detail:
            return redirect(
                url_for(
                    "restaurant_parking",
                    line_user_id=current_user_id,
                    location_id=detail.get("locationId") or location_id,
                    notebook_id=notebook.get("notebook_id") or "",
                    chat_context=chat_context,
                    chat_group_id=chat_group_id,
                ),
                code=302,
            )

    html = render_template(
        "restaurant_parking.html",
        line_user_id=current_user_id,
        notebook=None,
        location={
            "title": str(request.args.get("name", "") or "").strip(),
            "address": str(request.args.get("address", "") or "").strip(),
            "lat": lat,
            "lng": lng,
            "parkingCacheJson": [],
            "parkingCacheUpdatedAt": None,
        },
        back_url="",
        refresh_url="",
        cache_url="",
        lots_url=url_for("place_parking_lots", lat=lat, lng=lng),
    )
    resp = make_response(html)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.route("/u/parking/lots")
def place_parking_lots():
    if not _current_user_id():
        return jsonify({"ok": False, "error": "LINE login required"}), 401
    coordinates = _request_coordinates()
    if coordinates is None:
        return jsonify({"ok": False, "error": "Invalid coordinates"}), 400
    lat, lng = coordinates
    try:
        # Overpass answers in about a second, so the page waits for it instead of polling a cache.
        lots = fetch_nearby_parking_lots(lat, lng, radius=500, mode="all")
    except Exception as err:
        print(f"[parking-lots] failed lat={lat} lng={lng} err={err}")
        return jsonify({"ok": False, "error": "停車場資料暫時查不到"}), 502
    return jsonify({"ok": True, "lots": lots})


@app.route("/u/polls")
def poll_page():
    current_user_id = _current_user_id()
    if not current_user_id:
        return redirect(url_for("line_redirect", next=request.full_path.rstrip("?")), code=302)

    notebook_id = request.args.get("notebook_id", "")
    group_id = str(request.args.get("group_id", "") or "").strip()
    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook_for_poll(conn, current_user_id, notebook_id, group_id=group_id)
        if not notebook:
            return "食記不存在或沒有存取權限", 404
        if notebook.get("notebook_type") != "group":
            return redirect(_build_user_map_url(current_user_id, notebook_id=notebook.get("notebook_id") or ""), code=302)

        html = render_template(
            "poll.html",
            line_user_id=current_user_id,
            notebook_id=notebook.get("notebook_id") or notebook_id,
            group_id=group_id or notebook.get("owner_group_id") or "",
            maps_api_key=_google_maps_api_key(),
        )
        resp = make_response(html)
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        return resp
    finally:
        if conn is not None:
            conn.close()


@app.route("/api/polls/context")
@app.route("/u/polls/api/context")
def poll_context():
    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401

    notebook_id = request.args.get("notebook_id", "")
    group_id = str(request.args.get("group_id", "") or "").strip()
    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook_for_poll(conn, current_user_id, notebook_id, group_id=group_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        if notebook.get("notebook_type") != "group":
            return jsonify({"error": "此功能僅限群組食記"}), 400
        locations = [_serialize_poll_location(row) for row in _fetch_locations_for_notebook(conn, current_user_id, notebook)]
        poll_rows = _list_polls_for_notebook(conn, notebook.get("notebook_id") or "", notebook.get("owner_group_id") or "")
        poll_payloads = [_build_poll_payload(conn, row, current_user_id) for row in poll_rows]
        payload = next((item for item in poll_payloads if item.get("status") == "open"), None)
        return jsonify({
            "ok": True,
            "notebook": notebook,
            "poll": payload,
            "polls": poll_payloads,
            "locations": locations,
            "defaultTitle": _default_poll_title(),
            "defaultDeadlineAt": _default_poll_deadline().isoformat(),
            "defaultDeadlineLabel": _format_poll_deadline_label(_default_poll_deadline()),
        })
    except NormalizedPlaceReadUnavailable as err:
        return jsonify({
            "error": "Normalized place storage is unavailable",
            "code": err.code,
        }), 503
    except Exception as err:
        print(f"Error loading poll context for {current_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/api/polls", methods=["POST"])
@app.route("/u/polls/api/create", methods=["POST"])
def create_or_update_poll():
    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401

    payload = request.get_json(silent=True) or {}
    notebook_id = str(payload.get("notebook_id") or "").strip()
    group_id = str(payload.get("group_id") or "").strip()
    title = str(payload.get("title") or "").strip() or _default_poll_title()
    option_keys = payload.get("option_keys") or []
    if not isinstance(option_keys, list):
        option_keys = []
    custom_options = _build_custom_poll_option_payload(payload.get("custom_options") or [])
    settings = _normalize_poll_settings(payload.get("settings") or {})
    date_slots = _normalize_poll_date_slots(payload.get("date_slots") or [])
    deadline_at = _parse_iso_datetime(str(payload.get("deadline_at") or ""))
    if deadline_at is None:
        deadline_at = _default_poll_deadline()

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook_for_poll(conn, current_user_id, notebook_id, group_id=group_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        if notebook.get("notebook_type") != "group":
            return jsonify({"error": "此功能僅限群組食記"}), 400

        locations = [_serialize_poll_location(row) for row in _fetch_locations_for_notebook(conn, current_user_id, notebook)]
        location_map = {item["optionKey"]: item for item in locations}
        selected_keys = [str(key or "").strip() for key in option_keys if str(key or "").strip() in location_map]
        selected_custom = custom_options
        if not selected_keys and not selected_custom and not date_slots:
            return jsonify({"error": "至少要設定一個餐廳或日期選項"}), 400

        _ensure_poll_tables(conn)
        poll = _find_active_poll(conn, notebook.get("notebook_id") or "", notebook.get("owner_group_id") or "")
        existing_settings = _normalize_poll_settings((poll or {}).get("settings_json") or {})
        existing_option_keys = set(_active_poll_option_keys(conn, poll["poll_id"])) if poll else set()
        existing_date_slots = set(_normalize_poll_date_slots((poll or {}).get("date_slots_json") or []))
        if poll and not existing_settings.get("allowNewOptions", True):
            requested_option_keys = set(selected_keys + [item["optionKey"] for item in selected_custom])
            requested_date_slots = set(date_slots)
            if not requested_option_keys.issubset(existing_option_keys) or not requested_date_slots.issubset(existing_date_slots):
                return jsonify({"error": "目前這輪投票不允許新增選項"}), 400
        poll_id = poll["poll_id"] if poll else str(uuid.uuid4())
        with conn.cursor() as cursor:
            if poll:
                cursor.execute(
                    """
                    UPDATE hoja_polls
                    SET title = %s,
                        deadline_at = %s,
                        settings_json = %s::jsonb,
                        date_slots_json = %s::jsonb,
                        status = 'open',
                        updated_at = NOW(),
                        closed_at = NULL
                    WHERE poll_id = %s
                    """,
                    (title, deadline_at, json.dumps(settings, ensure_ascii=False), json.dumps(date_slots, ensure_ascii=False), poll_id),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO hoja_polls (poll_id, group_id, notebook_id, title, status, deadline_at, created_by, settings_json, date_slots_json)
                    VALUES (%s, %s, %s, %s, 'open', %s, %s, %s::jsonb, %s::jsonb)
                    """,
                    (
                        poll_id,
                        notebook.get("owner_group_id") or "",
                        notebook.get("notebook_id") or "",
                        title,
                        deadline_at,
                        current_user_id,
                        json.dumps(settings, ensure_ascii=False),
                        json.dumps(date_slots, ensure_ascii=False),
                    ),
                )

            for key in selected_keys:
                item = location_map[key]
                cursor.execute(
                    """
                    INSERT INTO hoja_poll_options (
                        poll_id, shop_name, address, location_snapshot, is_active, created_by, removed_by, removed_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s::jsonb, TRUE, %s, NULL, NULL, NOW())
                    ON CONFLICT (poll_id, shop_name, address)
                    DO UPDATE SET
                        location_snapshot = EXCLUDED.location_snapshot,
                        is_active = TRUE,
                        removed_by = NULL,
                        removed_at = NULL,
                        updated_at = NOW()
                    """,
                    (poll_id, item["title"], item["address"], json.dumps(item, ensure_ascii=False), current_user_id),
                )

            for item in selected_custom:
                cursor.execute(
                    """
                    INSERT INTO hoja_poll_options (
                        poll_id, shop_name, address, location_snapshot, is_active, created_by, removed_by, removed_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s::jsonb, TRUE, %s, NULL, NULL, NOW())
                    ON CONFLICT (poll_id, shop_name, address)
                    DO UPDATE SET
                        location_snapshot = EXCLUDED.location_snapshot,
                        is_active = TRUE,
                        removed_by = NULL,
                        removed_at = NULL,
                        updated_at = NOW()
                    """,
                    (poll_id, item["title"], item["address"], json.dumps(item, ensure_ascii=False), current_user_id),
                )

            cursor.execute(
                """
                UPDATE hoja_poll_options
                SET is_active = FALSE,
                    removed_by = %s,
                    removed_at = NOW(),
                    updated_at = NOW()
                WHERE poll_id = %s
                  AND (shop_name || %s || address) <> ALL(%s)
                  AND is_active = TRUE
                """,
                (current_user_id, poll_id, "\u241f", selected_keys + [item["optionKey"] for item in selected_custom]),
            )

            cursor.execute(
                """
                UPDATE hoja_poll_votes v
                SET poll_option_id = NULL,
                    voted_at = NOW()
                WHERE v.poll_id = %s
                  AND v.poll_option_id IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1
                      FROM hoja_poll_options o
                      WHERE o.poll_option_id = v.poll_option_id
                        AND o.is_active = TRUE
                  )
                """,
                (poll_id,),
            )
            if date_slots:
                cursor.execute(
                    """
                    UPDATE hoja_poll_votes
                    SET date_slot = NULL,
                        voted_at = NOW()
                    WHERE poll_id = %s
                      AND date_slot IS NOT NULL
                      AND NOT (date_slot = ANY(%s::timestamptz[]))
                    """,
                    (poll_id, date_slots),
                )
            else:
                cursor.execute(
                    """
                    UPDATE hoja_poll_votes
                    SET date_slot = NULL,
                        voted_at = NOW()
                    WHERE poll_id = %s
                      AND date_slot IS NOT NULL
                    """,
                    (poll_id,),
                )
            cursor.execute(
                """
                DELETE FROM hoja_poll_votes
                WHERE poll_id = %s
                  AND poll_option_id IS NULL
                  AND date_slot IS NULL
                """,
                (poll_id,),
            )

        _record_poll_activity(
            conn,
            poll_id,
            current_user_id,
            "create_or_update_poll",
            {
                "title": title,
                "option_count": len(selected_keys) + len(selected_custom),
                "date_slot_count": len(date_slots),
                "settings": settings,
            },
        )
        conn.commit()
        return jsonify({"ok": True, "pollId": poll_id})
    except NormalizedPlaceReadUnavailable as err:
        if conn is not None:
            conn.rollback()
        return jsonify({"error": "Normalized place storage is unavailable", "code": err.code}), 503
    except Exception as err:
        if conn is not None:
            conn.rollback()
        print(f"Error creating poll for {current_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/api/polls/<poll_id>")
@app.route("/u/polls/api/<poll_id>")
def get_poll_detail(poll_id: str):
    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    group_id = str(request.args.get("group_id", "") or "").strip()
    conn = None
    try:
        conn = _get_db_connection()
        poll = _load_poll(conn, poll_id)
        if not poll:
            return jsonify({"error": "Poll not found"}), 404
        notebook = _resolve_notebook_for_poll(conn, current_user_id, poll.get("notebook_id") or "", group_id=group_id or poll.get("group_id") or "")
        if not notebook:
            return jsonify({"error": "Forbidden"}), 403
        payload = _build_poll_payload(conn, poll, current_user_id)
        return jsonify({"ok": True, "poll": payload, "notebook": notebook})
    except Exception as err:
        print(f"Error loading poll {poll_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/api/polls/<poll_id>/vote", methods=["POST"])
@app.route("/u/polls/api/<poll_id>/vote", methods=["POST"])
def submit_poll_vote(poll_id: str):
    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    payload = request.get_json(silent=True) or {}
    option_id = payload.get("poll_option_id")
    raw_date_slot = str(payload.get("date_slot") or "").strip()
    group_id = str(payload.get("group_id") or "").strip()
    conn = None
    try:
        conn = _get_db_connection()
        poll = _load_poll(conn, poll_id)
        if not poll:
            return jsonify({"error": "Poll not found"}), 404
        notebook = _resolve_notebook_for_poll(conn, current_user_id, poll.get("notebook_id") or "", group_id=group_id or poll.get("group_id") or "")
        if not notebook:
            return jsonify({"error": "Forbidden"}), 403
        if poll.get("status") != "open":
            return jsonify({"error": "投票已截止"}), 400
        date_slots = _normalize_poll_date_slots(poll.get("date_slots_json") or [])
        selected_date_slot = _parse_iso_datetime(raw_date_slot).isoformat() if _parse_iso_datetime(raw_date_slot) else None
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT poll_option_id, is_active
                FROM hoja_poll_options
                WHERE poll_id = %s
                ORDER BY created_at ASC, poll_option_id ASC
                """,
                (poll_id,),
            )
            option_rows = cursor.fetchall() or []
            active_option_rows = [row for row in option_rows if row.get("is_active")]
            selected_option_id = None
            if option_id not in (None, "", "null"):
                try:
                    selected_option_id = int(option_id)
                except (TypeError, ValueError):
                    return jsonify({"error": "poll_option_id 格式錯誤"}), 400
            elif len(active_option_rows) == 1:
                selected_option_id = int(active_option_rows[0]["poll_option_id"])

            if selected_option_id is not None:
                option = next((row for row in active_option_rows if int(row.get("poll_option_id") or 0) == selected_option_id), None)
                if not option:
                    return jsonify({"error": "候選餐廳已停用"}), 400
            if not selected_date_slot and len(date_slots) == 1:
                selected_date_slot = date_slots[0]
            if selected_date_slot and selected_date_slot not in date_slots:
                return jsonify({"error": "日期選項不存在"}), 400
            if selected_option_id is None and not selected_date_slot:
                return jsonify({"error": "請至少選擇一個餐廳或日期"}), 400
            cursor.execute(
                """
                INSERT INTO hoja_poll_votes (poll_id, line_user_id, poll_option_id, date_slot, voted_at)
                VALUES (%s, %s, %s, %s, NOW())
                ON CONFLICT (poll_id, line_user_id)
                DO UPDATE SET poll_option_id = EXCLUDED.poll_option_id, date_slot = EXCLUDED.date_slot, voted_at = NOW()
                """,
                (poll_id, current_user_id, selected_option_id, selected_date_slot),
            )
        _record_poll_activity(conn, poll_id, current_user_id, "vote", {"poll_option_id": selected_option_id, "date_slot": selected_date_slot})
        conn.commit()
        return jsonify({"ok": True})
    except Exception as err:
        if conn is not None:
            conn.rollback()
        print(f"Error submitting poll vote {poll_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/api/polls/<poll_id>/options/sync", methods=["POST"])
@app.route("/u/polls/api/<poll_id>/options/sync", methods=["POST"])
def sync_poll_options(poll_id: str):
    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    payload = request.get_json(silent=True) or {}
    group_id = str(payload.get("group_id") or "").strip()
    option_keys = payload.get("option_keys") or []
    if not isinstance(option_keys, list):
        option_keys = []
    conn = None
    try:
        conn = _get_db_connection()
        poll = _load_poll(conn, poll_id)
        if not poll:
            return jsonify({"error": "Poll not found"}), 404
        notebook = _resolve_notebook_for_poll(conn, current_user_id, poll.get("notebook_id") or "", group_id=group_id or poll.get("group_id") or "")
        if not notebook:
            return jsonify({"error": "Forbidden"}), 403
        if poll.get("status") != "open":
            return jsonify({"error": "投票已截止"}), 400
        existing_settings = _normalize_poll_settings((poll or {}).get("settings_json") or {})
        locations = [_serialize_poll_location(row) for row in _fetch_locations_for_notebook(conn, current_user_id, notebook)]
        location_map = {item["optionKey"]: item for item in locations}
        selected_keys = [str(key or "").strip() for key in option_keys if str(key or "").strip() in location_map]
        if not selected_keys:
            return jsonify({"error": "至少要保留一間候選餐廳"}), 400
        if not existing_settings.get("allowNewOptions", True):
            existing_option_keys = set(_active_poll_option_keys(conn, poll_id))
            if not set(selected_keys).issubset(existing_option_keys):
                return jsonify({"error": "目前這輪投票不允許新增選項"}), 400
        with conn.cursor() as cursor:
            for key in selected_keys:
                item = location_map[key]
                cursor.execute(
                    """
                    INSERT INTO hoja_poll_options (
                        poll_id, shop_name, address, location_snapshot, is_active, created_by, removed_by, removed_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s::jsonb, TRUE, %s, NULL, NULL, NOW())
                    ON CONFLICT (poll_id, shop_name, address)
                    DO UPDATE SET
                        location_snapshot = EXCLUDED.location_snapshot,
                        is_active = TRUE,
                        removed_by = NULL,
                        removed_at = NULL,
                        updated_at = NOW()
                    """,
                    (poll_id, item["title"], item["address"], json.dumps(item, ensure_ascii=False), current_user_id),
                )
            cursor.execute(
                """
                UPDATE hoja_poll_options
                SET is_active = FALSE,
                    removed_by = %s,
                    removed_at = NOW(),
                    updated_at = NOW()
                WHERE poll_id = %s
                  AND (shop_name || %s || address) <> ALL(%s)
                  AND is_active = TRUE
                """,
                (current_user_id, poll_id, "\u241f", selected_keys),
            )
            cursor.execute(
                """
                UPDATE hoja_poll_votes v
                SET poll_option_id = NULL,
                    voted_at = NOW()
                WHERE v.poll_id = %s
                  AND v.poll_option_id IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1
                      FROM hoja_poll_options o
                      WHERE o.poll_option_id = v.poll_option_id
                        AND o.is_active = TRUE
                  )
                """,
                (poll_id,),
            )
            cursor.execute(
                """
                DELETE FROM hoja_poll_votes
                WHERE poll_id = %s
                  AND poll_option_id IS NULL
                  AND date_slot IS NULL
                """,
                (poll_id,),
            )
        _record_poll_activity(conn, poll_id, current_user_id, "sync_options", {"option_count": len(selected_keys)})
        conn.commit()
        return jsonify({"ok": True})
    except NormalizedPlaceReadUnavailable as err:
        if conn is not None:
            conn.rollback()
        return jsonify({"error": "Normalized place storage is unavailable", "code": err.code}), 503
    except Exception as err:
        if conn is not None:
            conn.rollback()
        print(f"Error syncing poll options {poll_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/api/polls/<poll_id>/close", methods=["POST"])
@app.route("/u/polls/api/<poll_id>/close", methods=["POST"])
def close_poll_early(poll_id: str):
    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    payload = request.get_json(silent=True) or {}
    group_id = str(payload.get("group_id") or "").strip()
    conn = None
    try:
        conn = _get_db_connection()
        poll = _load_poll(conn, poll_id)
        if not poll:
            return jsonify({"error": "Poll not found"}), 404
        notebook = _resolve_notebook_for_poll(conn, current_user_id, poll.get("notebook_id") or "", group_id=group_id or poll.get("group_id") or "")
        if not notebook:
            return jsonify({"error": "Forbidden"}), 403
        if poll.get("status") != "open":
            return jsonify({"ok": True, "alreadyClosed": True})
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE hoja_polls
                SET status = 'closed',
                    closed_at = NOW(),
                    updated_at = NOW()
                WHERE poll_id = %s
                """,
                (poll_id,),
            )
        _record_poll_activity(conn, poll_id, current_user_id, "close_poll", {})
        conn.commit()
        return jsonify({"ok": True})
    except Exception as err:
        if conn is not None:
            conn.rollback()
        print(f"Error closing poll {poll_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/u/google/bind")
def google_bind_start():
    current_user_id = _current_user_id()
    if not current_user_id:
        return redirect(url_for("line_redirect"), code=302)

    if not _google_client_id() or not _google_client_secret():
        return "Google OAuth is not configured", 500

    state = secrets.token_urlsafe(24)
    session["google_oauth_state"] = state
    session["google_oauth_line_user_id"] = current_user_id
    return redirect(_google_auth_url(state), code=302)


@app.route("/u/google/callback")
def google_bind_callback():
    if request.args.get("error"):
        return f"Google OAuth failed: {request.args.get('error')}", 400

    code = request.args.get("code", "")
    state = request.args.get("state", "")
    expected = session.pop("google_oauth_state", "")
    bind_user = session.pop("google_oauth_line_user_id", "")

    if not code or not state or state != expected or not _is_valid_user_id(bind_user):
        return "Invalid OAuth callback", 400

    try:
        token_payload = _google_exchange_code_for_tokens(code)
    except Exception as err:
        return f"Google token exchange failed: {err}", 400

    refresh_token = str(token_payload.get("refresh_token") or "").strip()
    if not refresh_token:
        return "Google did not return refresh token (try revoke & bind again)", 400

    conn = None
    try:
        conn = _get_db_connection()
        _get_or_create_user_preferences(conn, bind_user)
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE hoja_user_preferences
                SET google_refresh_token = %s, updated_at = NOW()
                WHERE line_user_id = %s
                """,
                (refresh_token, bind_user),
            )
        conn.commit()
    finally:
        if conn is not None:
            conn.close()

    return redirect(_build_user_map_url(bind_user, DEFAULT_FALLBACK_LAT, DEFAULT_FALLBACK_LNG), code=302)


@app.route("/u/account")
def account_manage_self():
    current_user_id = _current_user_id()
    if not current_user_id:
        return redirect(url_for("line_redirect", next="/u/account"), code=302)
    return redirect(url_for("account_manage", line_user_id=current_user_id), code=302)


@app.route("/u/<line_user_id>/account")
def account_manage(line_user_id):
    if not _is_valid_user_id(line_user_id):
        return "Invalid LINE user id", 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return redirect(url_for("line_redirect"), code=302)
    if current_user_id != line_user_id:
        return redirect(url_for("account_manage", line_user_id=current_user_id), code=302)

    return render_template("account.html", line_user_id=line_user_id)


@app.route("/u/<line_user_id>/account/summary")
def account_summary(line_user_id):
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Invalid LINE user id"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    conn = None
    try:
        conn = _get_db_connection()
        pref = _get_or_create_user_preferences(conn, line_user_id) or {}
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT notebook_id, source_table_name
                FROM hoja_notebooks
                WHERE notebook_type = 'personal' AND owner_user_id = %s
                """,
                (line_user_id,),
            )
            notebooks = cursor.fetchall() or []

        food = 0
        with conn.cursor() as cursor:
            for nb in notebooks:
                table_name = nb.get("source_table_name")
                if not table_name:
                    continue
                try:
                    cursor.execute(
                        sql.SQL("SELECT COUNT(*) FROM {} WHERE COALESCE(NULLIF(BTRIM(post_url), ''), NULL) IS NOT NULL").format(
                            sql.Identifier(table_name)
                        )
                    )
                    food += int(cursor.fetchone()[0] or 0)
                except Exception:
                    continue

        level = max(1, min(5, 1 + (food // 10)))
        line_name = _fetch_line_display_name(line_user_id) or (pref.get("account_name") or "")

        return jsonify(
            {
                "ok": True,
                "line_name": line_name,
                "line_user_id": line_user_id,
                "dog_food": food,
                "hoja_level": level,
                "achievements": [],
                "special_focus": pref.get("concern_points") or "",
            }
        )
    except Exception as err:
        print(f"Error loading account summary for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/u/<line_user_id>/account/logs")
def account_logs_page(line_user_id):
    if not _is_valid_user_id(line_user_id):
        return "Invalid LINE user id", 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return redirect(url_for("line_redirect", next=f"/u/{line_user_id}/account/logs"), code=302)
    if current_user_id != line_user_id:
        return redirect(url_for("account_logs_page", line_user_id=current_user_id), code=302)

    return render_template("account_logs.html", line_user_id=line_user_id)


@app.route("/u/<line_user_id>/account/logs/data")
def account_logs_data(line_user_id):
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Invalid LINE user id"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    limit = request.args.get("limit", "100")
    try:
        limit_value = max(1, min(200, int(limit)))
    except Exception:
        limit_value = 100

    conn = None
    try:
        conn = _get_db_connection()
        _ensure_event_log_table(conn)
        _ensure_notebook_registry_table(conn)
        _ensure_notebook_members_table(conn)
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                WITH accessible_notebooks AS (
                    SELECT notebook_id
                    FROM hoja_notebooks
                    WHERE owner_user_id = %s
                    UNION
                    SELECT notebook_id
                    FROM hoja_notebook_members
                    WHERE line_user_id = %s
                )
                SELECT
                    id,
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
                FROM hoja_event_logs
                WHERE actor_line_user_id = %s
                   OR notebook_id IN (SELECT notebook_id FROM accessible_notebooks)
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,
                (line_user_id, line_user_id, line_user_id, limit_value),
            )
            rows = cursor.fetchall() or []

        logs = []
        for row in rows:
            detail = row.get("detail_json") or {}
            if not isinstance(detail, dict):
                detail = {}
            logs.append(
                {
                    "id": row.get("id"),
                    "created_at": row.get("created_at").isoformat() if row.get("created_at") else "",
                    "actor_line_user_id": row.get("actor_line_user_id") or "",
                    "chat_type": row.get("chat_type") or "",
                    "chat_group_id": row.get("chat_group_id") or "",
                    "chat_name": row.get("chat_name") or "",
                    "notebook_id": row.get("notebook_id") or "",
                    "source_table_name": row.get("source_table_name") or "",
                    "platform": row.get("platform") or "",
                    "event_type": row.get("event_type") or "",
                    "status": row.get("status") or "",
                    "message": row.get("message") or "",
                    "source_url": row.get("source_url") or "",
                    "detail": detail,
                }
            )

        return jsonify({"ok": True, "logs": logs})
    except Exception as err:
        print(f"Error loading account logs for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/u/admin")
def admin_console_page():
    current_user_id = _current_user_id()
    if not current_user_id:
        return redirect(url_for("line_redirect", next="/u/admin"), code=302)

    current, err = _require_admin_user()
    if err:
        return err
    return render_template("admin.html", line_user_id=current)


@app.route("/api/admin/config", methods=["GET", "POST"])
@app.route("/u/admin/config", methods=["GET", "POST"])
def admin_config_api():
    print(
        "[admin-config] "
        f"method={request.method} ip={request.headers.get('X-Forwarded-For', request.remote_addr)} "
        f"ua={request.headers.get('User-Agent', '')[:120]}"
    )
    _, err = _require_admin_user()
    if err:
        return err

    conn = None
    try:
        conn = _get_db_connection()
        _ensure_admin_tables(conn)
        if request.method == "GET":
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT config_key, config_value, updated_at FROM hoja_global_config ORDER BY config_key")
                rows = cur.fetchall() or []
            return jsonify({"ok": True, "items": rows})

        payload = request.get_json(silent=True) or {}
        items = payload.get("items") or {}
        if not isinstance(items, dict):
            return jsonify({"error": "items must be object"}), 400

        allow = {
            "hf_model", "google_link_strategy", "llm_temperature", "llm_max_tokens",
            "openai_api_key", "gemini_api_key", "claude_api_key", "deepseek_api_key",
            "ig_cookie_mode", "ig_cookie", "advanced_hoja_min_level",
            "gemini_cli_enabled", "gemini_cli_model",
            "agicto_api_key", "agicto_chat_model", "agicto_base_url", "agicto_timeout_seconds"
        }
        with conn.cursor() as cur:
            for k, v in items.items():
                if k not in allow:
                    continue
                cur.execute(
                    """
                    INSERT INTO hoja_global_config (config_key, config_value, updated_at)
                    VALUES (%s, %s, NOW())
                    ON CONFLICT (config_key) DO UPDATE SET
                        config_value = EXCLUDED.config_value,
                        updated_at = NOW()
                    """,
                    (k, str(v)),
                )
        conn.commit()
        return jsonify({"ok": True})
    except Exception as err2:
        print(f"admin config api error: {err2}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/api/admin/usage")
@app.route("/u/admin/usage")
def admin_usage_api():
    print(
        "[admin-usage] "
        f"method={request.method} ip={request.headers.get('X-Forwarded-For', request.remote_addr)} "
        f"ua={request.headers.get('User-Agent', '')[:120]} qs={request.query_string.decode('utf-8', 'ignore')[:200]}"
    )
    _, err = _require_admin_user()
    if err:
        return err

    hours = _parse_float(request.args.get("hours"), 24.0)
    if hours <= 0:
        hours = 24.0

    conn = None
    try:
        conn = _get_db_connection()
        _ensure_admin_tables(conn)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT
                    provider,
                    model,
                    endpoint,
                    COUNT(*) AS calls,
                    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens
                FROM hoja_api_usage
                WHERE created_at >= NOW() - (%s || ' hours')::interval
                GROUP BY provider, model, endpoint
                ORDER BY total_tokens DESC
                """,
                (str(int(hours)),),
            )
            rows = cur.fetchall() or []
        return jsonify({"ok": True, "rows": rows, "hours": int(hours)})
    except Exception as err2:
        print(f"admin usage api error: {err2}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/u/admin/ig_cookie_status")
def admin_ig_cookie_status():
    _, err = _require_admin_user()
    if err:
        return err

    conn = None
    try:
        conn = _get_db_connection()
        _ensure_admin_tables(conn)
        cfg = {}
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT config_key, config_value
                FROM hoja_global_config
                WHERE config_key IN ('ig_cookie_mode', 'ig_cookie')
                """
            )
            for row in cur.fetchall() or []:
                cfg[str(row.get('config_key'))] = str(row.get('config_value') or '')

        mode = (cfg.get('ig_cookie_mode') or os.getenv('IG_COOKIE_MODE', 'optional')).strip().lower() or 'optional'
        raw_cookie = cfg.get('ig_cookie') or os.getenv('IG_COOKIE', '')
        cookie_present = bool(str(raw_cookie or '').strip())

        valid = False
        detail = 'no-cookie'
        if cookie_present:
            try:
                cookie_map = {}
                for part in str(raw_cookie).split(';'):
                    if '=' not in part:
                        continue
                    k, v = part.split('=', 1)
                    k = k.strip(); v = v.strip()
                    if k:
                        cookie_map[k] = v
                test_resp = requests.get(
                    'https://www.instagram.com/accounts/edit/',
                    headers={
                        'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
                        'Accept-Language': 'zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7',
                    },
                    cookies=cookie_map,
                    timeout=10,
                    allow_redirects=True,
                )
                text = (test_resp.text or '').lower()
                if test_resp.status_code == 200 and 'login' not in text[:1200]:
                    valid = True
                    detail = 'ok'
                else:
                    detail = f'http-{test_resp.status_code}'
            except Exception as e:
                detail = f'check-error: {e}'

        return jsonify({
            'ok': True,
            'ig_cookie_mode': mode,
            'cookie_present': cookie_present,
            'session_valid': valid,
            'detail': detail,
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/get_locations")
def get_locations():
    line_user_id = request.args.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    notebook_id = request.args.get("notebook_id", "")

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        locations = _fetch_locations_for_notebook(conn, current_user_id, notebook)

        return jsonify({
            "notebook": notebook,
            "locations": locations,
        })
    except NormalizedPlaceReadUnavailable as err:
        return jsonify({
            "error": "Normalized place storage is unavailable",
            "code": err.code,
            "notebook": {"notebook_id": notebook_id},
        }), 503
    except psycopg2.errors.UndefinedTable:
        return jsonify({"notebook": {"notebook_id": notebook_id}, "locations": []})
    except Exception as err:
        print(f"Error fetching locations for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


def _ensure_search_tag_tables(conn, *, commit=True):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_search_tags (
                tag_name TEXT PRIMARY KEY,
                category TEXT,
                sort_order INTEGER NOT NULL DEFAULT 0,
                active BOOLEAN NOT NULL DEFAULT TRUE,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_location_tags (
                notebook_id TEXT NOT NULL,
                shop_name TEXT NOT NULL,
                address TEXT NOT NULL,
                tags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (notebook_id, shop_name, address)
            )
            """
        )
    if commit:
        conn.commit()


def _sync_master_tags(conn, *, commit=True):
    _ensure_search_tag_tables(conn, commit=False)
    with conn.cursor() as cursor:
        for idx, tag in enumerate(SEARCH_TAG_SEEDS, start=1):
            cursor.execute(
                """
                INSERT INTO hoja_search_tags (tag_name, category, sort_order, active, updated_at)
                VALUES (%s, %s, %s, TRUE, NOW())
                ON CONFLICT (tag_name) DO UPDATE SET
                    sort_order = EXCLUDED.sort_order,
                    active = TRUE,
                    updated_at = NOW()
                """,
                (tag, "default", idx),
            )
    if commit:
        conn.commit()


def _extract_tags_from_text(text: str, allowed_tags):
    base = str(text or "").strip().lower()
    if not base:
        return []
    out = []
    for tag in (allowed_tags or []):
        t = str(tag or "").strip()
        if not t:
            continue
        if t.lower() in base:
            out.append(t)
    return out[:20]


def _upsert_location_tags(conn, notebook_id: str, shop_name: str, address: str, tags, *, commit=True):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO hoja_location_tags (notebook_id, shop_name, address, tags_json, updated_at)
            VALUES (%s, %s, %s, %s::jsonb, NOW())
            ON CONFLICT (notebook_id, shop_name, address) DO UPDATE SET
                tags_json = EXCLUDED.tags_json,
                updated_at = NOW()
            """,
            (notebook_id, shop_name, address, json.dumps(tags or [], ensure_ascii=False)),
        )
    if commit:
        conn.commit()


def _load_location_tags_map(conn, notebook_id: str) -> dict:
    _ensure_search_tag_tables(conn)
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT shop_name, address, tags_json
            FROM hoja_location_tags
            WHERE notebook_id = %s
            """,
            (notebook_id,),
        )
        rows = cursor.fetchall() or []
    out = {}
    for row in rows:
        key = _location_option_key(row.get("shop_name"), row.get("address"))
        tags = [str(tag or "").strip() for tag in (row.get("tags_json") or []) if str(tag or "").strip()]
        out[key] = tags
    return out


def _set_location_downrank(conn, notebook_id: str, shop_name: str, address: str, downranked: bool):
    notebook = str(notebook_id or "").strip()
    title = str(shop_name or "").strip()
    addr = str(address or "").strip()
    if not notebook or not title:
        return
    existing = _load_location_tags_map(conn, notebook).get(_location_option_key(title, addr), [])
    tag_set = [tag for tag in existing if tag != "__downrank__"]
    if downranked:
        tag_set.append("__downrank__")
    deduped = []
    for tag in tag_set:
        if tag not in deduped:
            deduped.append(tag)
    _upsert_location_tags(conn, notebook, title, addr, deduped)


@app.route("/search_tags", methods=["GET"])
@app.route("/u/search_tags", methods=["GET"])
def search_tags():
    line_user_id = request.args.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    notebook_id = request.args.get("notebook_id", "")
    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        table_name = notebook["source_table_name"]

        _sync_master_tags(conn)

        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("SELECT tag_name FROM hoja_search_tags WHERE active = TRUE ORDER BY sort_order ASC")
            master_tags = [str(r.get("tag_name") or "").strip() for r in (cursor.fetchall() or []) if str(r.get("tag_name") or "").strip()]

            cursor.execute(
                """
                SELECT tags_json
                FROM hoja_location_tags
                WHERE notebook_id = %s
                ORDER BY updated_at DESC
                LIMIT 500
                """,
                (notebook.get("notebook_id") or notebook_id,),
            )
            tag_rows = cursor.fetchall() or []

        usage = Counter()
        for row in tag_rows:
            for t in (row.get("tags_json") or []):
                tt = str(t or "").strip()
                if tt:
                    usage[tt] += 1

        ranked = [t for t, _ in usage.most_common() if t in master_tags]
        merged = []
        for t in ranked + master_tags:
            if t in merged:
                continue
            if any(k in t for k in ADDRESS_LIKE_KEYWORDS):
                continue
            merged.append(t)
            if len(merged) >= 120:
                break

        return jsonify({"tags": merged[:120], "display_tags": merged[:8]})
    except Exception as err:
        print(f"Error loading search tags for {line_user_id}: {err}")
        return jsonify({"tags": SEARCH_TAG_SEEDS[:120], "display_tags": SEARCH_TAG_SEEDS[:8]})
    finally:
        if conn is not None:
            conn.close()


@app.route("/locations/downrank", methods=["POST"])
@app.route("/u/locations/downrank", methods=["POST"])
def update_location_downrank():
    payload = request.get_json(silent=True) or {}
    line_user_id = str(payload.get("line_user_id") or "").strip()
    notebook_id = str(payload.get("notebook_id") or "").strip()
    title = str(payload.get("title") or "").strip()
    address = str(payload.get("address") or "").strip()
    downranked = bool(payload.get("downranked"))

    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400
    if not title:
        return jsonify({"error": "title is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        _set_location_downrank(conn, notebook.get("notebook_id") or notebook_id, title, address, downranked)
        return jsonify({"ok": True, "downranked": downranked})
    except Exception as err:
        if conn is not None:
            conn.rollback()
        print(f"Error updating downrank for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


# --- 免費的附近餐廳搜尋（OpenStreetMap 資料，不需要 API key、不計費）-------------
# Photon 與 Nominatim 都是 OSM 社群提供的免費服務。兩者都要求合理使用：
# Nominatim 限制每秒 1 次請求並要求可識別的 User-Agent，所以查詢結果一律進 DB 快取。
FREE_PLACE_CACHE_TTL_DAYS = 7
FREE_PLACE_USER_AGENT = "HojaFoodMap/1.0 (+https://twtools.xyz)"
FREE_PLACE_FOOD_VALUES = {
    "restaurant", "cafe", "fast_food", "bar", "pub", "bakery",
    "food_court", "ice_cream", "deli", "confectionery",
}
FREE_PLACE_KIND_LABELS = {
    "restaurant": "餐廳",
    "cafe": "咖啡廳",
    "fast_food": "快餐",
    "bar": "酒吧",
    "pub": "小酒館",
    "bakery": "麵包店",
    "food_court": "美食廣場",
    "ice_cream": "冰品",
    "deli": "熟食",
    "confectionery": "甜點",
}


def _haversine_km(lat1, lng1, lat2, lng2) -> float:
    radius_km = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * radius_km * math.asin(min(1.0, math.sqrt(a)))


def _ensure_free_place_cache_table(conn):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_free_place_cache (
                cache_key TEXT PRIMARY KEY,
                payload_json JSONB NOT NULL,
                source TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _free_place_cache_key(keyword: str, lat: float, lng: float) -> str:
    # 中心點取到小數 2 位（約 1.1km 網格），讓附近的查詢共用同一份快取。
    # 搜尋已不設距離上限，因此 cache key 不再包含半徑。
    return "|".join([
        keyword.strip().lower(),
        f"{round(lat, 2):.2f}",
        f"{round(lng, 2):.2f}",
    ])


def _read_free_place_cache(conn, cache_key: str):
    _ensure_free_place_cache_table(conn)
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT payload_json, source
            FROM hoja_free_place_cache
            WHERE cache_key = %s
              AND created_at > NOW() - make_interval(days => %s)
            """,
            (cache_key, FREE_PLACE_CACHE_TTL_DAYS),
        )
        row = cursor.fetchone()
    if not row:
        return None
    payload = row.get("payload_json")
    if isinstance(payload, list):
        return {"rows": payload, "source": row.get("source") or "cache"}
    if isinstance(payload, dict):
        return {"rows": payload.get("rows") or [], "source": row.get("source") or "cache"}
    return None


def _write_free_place_cache(conn, cache_key: str, rows, source: str):
    _ensure_free_place_cache_table(conn)
    with conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO hoja_free_place_cache (cache_key, payload_json, source, created_at)
            VALUES (%s, %s::jsonb, %s, NOW())
            ON CONFLICT (cache_key) DO UPDATE SET
                payload_json = EXCLUDED.payload_json,
                source = EXCLUDED.source,
                created_at = NOW()
            """,
            (cache_key, json.dumps(rows, ensure_ascii=False), source),
        )
    conn.commit()


def _normalize_free_place_row(name, kind, lat, lng, address, center_lat, center_lng):
    name = str(name or "").strip()
    if not name:
        return None
    try:
        lat_f = float(lat)
        lng_f = float(lng)
    except (TypeError, ValueError):
        return None
    address = str(address or "").strip()
    query = quote(f"{name} {address}".strip())
    return {
        "title": name,
        "address": address,
        "kind": FREE_PLACE_KIND_LABELS.get(kind, "餐廳"),
        "lat": lat_f,
        "lng": lng_f,
        "distanceKm": round(_haversine_km(center_lat, center_lng, lat_f, lng_f), 2),
        "googleUrl": f"https://www.google.com/maps/search/?api=1&query={query}",
        "source": "osm",
    }


def _compose_osm_address(parts: dict) -> str:
    ordered = [
        parts.get("city") or parts.get("town") or parts.get("county"),
        parts.get("suburb") or parts.get("district") or parts.get("city_district"),
        parts.get("road") or parts.get("street"),
        parts.get("house_number") or parts.get("housenumber"),
    ]
    return "".join([str(x).strip() for x in ordered if str(x or "").strip()])


def _search_places_photon(keyword: str, center_lat: float, center_lng: float, limit: int = 12):
    resp = requests.get(
        "https://photon.komoot.io/api/",
        params={
            "q": keyword,
            "limit": limit,
            "lat": center_lat,
            "lon": center_lng,
            "lang": "default",
        },
        headers={"User-Agent": FREE_PLACE_USER_AGENT},
        timeout=6,
    )
    if not resp.ok:
        raise RuntimeError(f"photon HTTP {resp.status_code}")
    out = []
    for feature in (resp.json() or {}).get("features") or []:
        props = feature.get("properties") or {}
        if str(props.get("osm_value") or "") not in FREE_PLACE_FOOD_VALUES:
            continue
        coords = ((feature.get("geometry") or {}).get("coordinates") or [None, None])
        row = _normalize_free_place_row(
            props.get("name"), props.get("osm_value"),
            coords[1], coords[0],
            _compose_osm_address(props),
            center_lat, center_lng,
        )
        if row:
            out.append(row)
    return out


def _search_places_nominatim(keyword: str, center_lat: float, center_lng: float, limit: int = 12):
    # viewbox 只作為排序偏好；bounded=0 允許回傳框外但更符合關鍵字的店家。
    bias_km = DEFAULT_MAX_DISTANCE_KM
    delta_lat = bias_km / 111.0
    delta_lng = bias_km / max(1e-6, 111.0 * math.cos(math.radians(center_lat)))
    resp = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={
            "q": keyword,
            "format": "jsonv2",
            "limit": limit,
            "countrycodes": "tw",
            "addressdetails": 1,
            "bounded": 0,
            "accept-language": "zh-TW",
            "viewbox": f"{center_lng - delta_lng},{center_lat + delta_lat},{center_lng + delta_lng},{center_lat - delta_lat}",
        },
        headers={"User-Agent": FREE_PLACE_USER_AGENT},
        timeout=8,
    )
    if not resp.ok:
        raise RuntimeError(f"nominatim HTTP {resp.status_code}")
    out = []
    for item in resp.json() or []:
        kind = str(item.get("type") or "")
        if kind not in FREE_PLACE_FOOD_VALUES:
            continue
        row = _normalize_free_place_row(
            item.get("name") or (item.get("display_name") or "").split(",")[0],
            kind,
            item.get("lat"), item.get("lon"),
            _compose_osm_address(item.get("address") or {}),
            center_lat, center_lng,
        )
        if row:
            out.append(row)
    return out


def _select_free_place_rows(rows, existing_keys, center_lat: float, center_lng: float, limit: int = 8):
    """Recompute distance, remove exact duplicate branches, and return nearest-first."""
    normalized_existing = {
        (str(key[0] or "").strip(), str(key[1] or "").strip())
        for key in (existing_keys or set())
        if isinstance(key, (tuple, list)) and len(key) >= 2
    }
    ranked = []
    for row in rows or []:
        normalized = dict(row)
        try:
            normalized["distanceKm"] = round(
                _haversine_km(
                    float(center_lat), float(center_lng),
                    float(normalized.get("lat")), float(normalized.get("lng")),
                ),
                2,
            )
        except (TypeError, ValueError):
            normalized["distanceKm"] = float(normalized.get("distanceKm") or float("inf"))
        ranked.append(normalized)
    ranked.sort(key=lambda row: float(row.get("distanceKm") or 0))

    out = []
    seen = set()
    for row in ranked:
        title = str(row.get("title") or "").strip()
        address = str(row.get("address") or "").strip()
        key = (title, address)
        if not title or key in seen or key in normalized_existing:
            continue
        seen.add(key)
        out.append(row)
    return out[:limit]


@app.route("/search_nearby_free", methods=["GET"])
@app.route("/u/search_nearby_free", methods=["GET"])
def search_nearby_free():
    line_user_id = str(request.args.get("line_user_id") or "").strip()
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    keyword = str(request.args.get("keyword") or "").strip()
    if len(keyword) < 2:
        return jsonify({"results": [], "source": "", "reason": "keyword_too_short"})

    center_lat = _parse_float(request.args.get("lat"), None)
    center_lng = _parse_float(request.args.get("lng"), None)
    if center_lat is None or center_lng is None:
        return jsonify({"error": "lat/lng are required"}), 400

    notebook_id = str(request.args.get("notebook_id") or "").strip()
    cache_key = _free_place_cache_key(keyword, center_lat, center_lng)

    rows = None
    source = ""
    conn = None
    existing_keys = set()
    try:
        conn = _get_db_connection()
        cached = _read_free_place_cache(conn, cache_key)
        if cached:
            rows = cached["rows"]
            source = cached["source"]

        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if notebook and notebook.get("source_table_name"):
            with conn.cursor() as cursor:
                cursor.execute(
                    sql.SQL("SELECT shop_name, COALESCE(NULLIF(BTRIM(address), ''), '') FROM {}").format(
                        sql.Identifier(notebook["source_table_name"])
                    )
                )
                for shop_name, address in (cursor.fetchall() or []):
                    existing_keys.add((str(shop_name or "").strip(), str(address or "").strip()))
    except Exception as err:
        print(f"search_nearby_free cache/notebook lookup failed: {err}")

    if rows is None:
        errors = []
        for label, fetch in (
            ("photon", lambda: _search_places_photon(keyword, center_lat, center_lng)),
            ("nominatim", lambda: _search_places_nominatim(keyword, center_lat, center_lng)),
        ):
            try:
                rows = fetch()
                source = label
                break
            except Exception as err:
                errors.append(f"{label}: {err}")
        if rows is None:
            print(f"search_nearby_free all providers failed -> {'; '.join(errors)}")
            if conn is not None:
                conn.close()
            return jsonify({"error": "免費地圖服務暫時無法連線，請稍後再試。", "results": []}), 502
        if conn is not None:
            try:
                _write_free_place_cache(conn, cache_key, rows, source)
            except Exception as err:
                print(f"search_nearby_free cache write failed: {err}")

    if conn is not None:
        conn.close()

    out = _select_free_place_rows(rows, existing_keys, center_lat, center_lng)
    return jsonify({"results": out, "source": source, "cached": source == "cache"})


@app.route("/search_more_restaurants", methods=["POST"])
@app.route("/u/search_more_restaurants", methods=["POST"])
def search_more_restaurants():
    payload = request.get_json(silent=True) or {}
    line_user_id = str(payload.get("line_user_id") or "").strip()
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    center_lat = _parse_float(payload.get("center_lat"), None)
    center_lng = _parse_float(payload.get("center_lng"), None)
    if center_lat is None or center_lng is None:
        return jsonify({"error": "center_lat/center_lng are required"}), 400

    radius_km = _parse_float(payload.get("radius_km"), DEFAULT_MAX_DISTANCE_KM)
    if radius_km is None or radius_km <= 0:
        radius_km = DEFAULT_MAX_DISTANCE_KM
    radius_m = int(max(500, min(50000, radius_km * 1000)))

    notebook_id = str(payload.get("notebook_id") or "").strip()

    tags = payload.get("tags") or []
    if isinstance(tags, str):
        tags = [tags]
    tags = [str(t).strip() for t in tags if str(t).strip()]
    query_text = str(payload.get("query") or "").strip()
    keyword = " ".join((tags + ([query_text] if query_text else []))[:6]).strip() or "餐廳"

    existing_keys = set()
    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if notebook and notebook.get("source_table_name"):
            with conn.cursor() as cursor:
                cursor.execute(
                    sql.SQL("SELECT shop_name, COALESCE(NULLIF(BTRIM(address), ''), '') FROM {}").format(
                        sql.Identifier(notebook["source_table_name"])
                    )
                )
                for n, a in (cursor.fetchall() or []):
                    existing_keys.add((str(n or "").strip(), str(a or "").strip()))
    except Exception:
        pass
    finally:
        if conn is not None:
            conn.close()

    api_key = _google_maps_api_key()
    if not api_key:
        return jsonify({"error": "Google API key missing"}), 500

    try:
        resp = requests.get(
            "https://maps.googleapis.com/maps/api/place/nearbysearch/json",
            params={
                "key": api_key,
                "location": f"{center_lat},{center_lng}",
                "radius": radius_m,
                "language": "zh-TW",
                "keyword": keyword,
                "type": "restaurant",
            },
            timeout=10,
        )
        data = resp.json() if resp.ok else {}
    except Exception as err:
        print(f"search_more_restaurants failed: {err}")
        return jsonify({"error": "Google search failed"}), 500

    out = []
    raw_rows = (data.get("results") or [])[:20]
    raw_rows.sort(key=lambda x: float(x.get("rating") or 0), reverse=True)
    seen = set()
    for item in raw_rows:
        name = str(item.get("name") or "").strip()
        addr = str(item.get("vicinity") or item.get("formatted_address") or "").strip()
        rating = item.get("rating")
        place_id = str(item.get("place_id") or "").strip()
        lat = ((item.get("geometry") or {}).get("location") or {}).get("lat")
        lng = ((item.get("geometry") or {}).get("location") or {}).get("lng")
        if not name or not addr:
            continue
        key = (name, addr)
        if key in existing_keys or key in seen:
            continue
        seen.add(key)
        total_reviews = item.get("user_ratings_total")
        summary = "Google 推薦"
        if total_reviews is not None:
            summary += f"（{total_reviews} 則評價）"

        fallback_query = quote(f"{name} {addr}".strip())
        google_url = (
            f"https://www.google.com/maps/search/?api=1&query={quote(name)}&query_place_id={place_id}"
            if place_id else
            f"https://www.google.com/maps/search/?api=1&query={fallback_query}"
        )

        out.append({
            "title": name,
            "address": addr,
            "description": summary,
            "postUrl": "",
            "googleUrl": google_url,
            "lat": lat,
            "lng": lng,
            "rating": rating,
            "ratingCount": total_reviews,
            "placeId": place_id,
        })
        if len(out) >= 5:
            break

    return jsonify({"results": out})


@app.route("/add_google_location", methods=["POST"])
@app.route("/u/add_google_location", methods=["POST"])
def add_google_location():
    payload = request.get_json(silent=True)
    if not isinstance(payload, Mapping):
        return jsonify({"error": "JSON object required"}), 400
    line_user_id = str(payload.get("line_user_id") or "").strip()
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    notebook_id = str(payload.get("notebook_id") or "").strip()
    title = str(payload.get("title") or "").strip()
    address = str(payload.get("address") or "").strip()
    google_url = str(payload.get("googleUrl") or "").strip()
    provider_place_id = str(payload.get("placeId") or "").strip()
    lat = payload.get("lat")
    lng = payload.get("lng")
    google_rating = payload.get("rating")
    google_rating_count = payload.get("ratingCount")
    if not title or not address:
        return jsonify({"error": "title and address are required"}), 400
    try:
        source_url = _google_import_source_url(google_url, provider_place_id, title, address)
    except ValueError as err:
        return jsonify({"error": str(err)}), 400

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        storage_version = _storage_version_for_notebook(notebook)
        if storage_version == 2 and not _normalized_place_read_cutover_ready():
            return jsonify({
                "error": "Normalized place cutover is not ready",
                "code": "normalized_place_cutover_not_ready",
            }), 503
        candidate = PlaceCandidate(
            display_name=title,
            address=address,
            latitude=_parse_float(lat, None),
            longitude=_parse_float(lng, None),
            provider="google_maps",
            provider_place_id=provider_place_id,
            google_maps_url=source_url,
            fields={
                "rating": google_rating,
                "userRatingCount": google_rating_count,
            },
        )
        place_service = _place_import_service(conn)
        # During phase 1 the legacy table remains the active reader, so every
        # import must mirror there as well.  Version 2 is normalized-only only
        # after the explicit Task-16 read-cutover gate is acknowledged.
        dual_write = (
            storage_version == 1
            or os.getenv("HOJA_PLACE_DUAL_WRITE", "false").lower() == "true"
        )
        queue_enrichment = False
        legacy_location_id = None
        with place_service.batch() as batch:
            result = batch.import_place(
                ImportRequest(
                    notebook_id=notebook["notebook_id"],
                    actor_user_id=current_user_id,
                    source_url=source_url,
                    candidate=candidate,
                )
            )
            if dual_write:
                legacy_location_id = _legacy_insert_google_location(
                    conn, notebook, candidate, result.place_id
                )
                queue_enrichment = result.duplicate_scope.value == "none"

        if queue_enrichment:
            _queue_google_enrichment(
                notebook["source_table_name"],
                legacy_location_id,
                candidate.display_name,
                candidate.address,
                expect_lat=candidate.latitude,
                expect_lng=candidate.longitude,
                notebook_id=notebook["notebook_id"],
                source_url=candidate.google_maps_url,
            )

        return jsonify({
            "ok": True,
            "placeId": result.place_id,
            "duplicateScope": result.duplicate_scope.value,
            "apiCallsMade": result.api_calls_made,
        })
    except Exception as err:
        print(f"Error adding google location for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


def _legacy_insert_google_location(conn, notebook, candidate, normalized_place_id):
    """Mirror an already-normalized import into the retiring notebook table.

    This compatibility path is called only when ``HOJA_PLACE_DUAL_WRITE`` is
    enabled inside the shared import batch.  It deliberately leaves transaction
    finalization to that batch so normalized and legacy writes succeed or fail
    together.
    """
    table_name = notebook["source_table_name"]
    _ensure_review_table_columns(conn, table_name, commit=False)
    location_id = _build_location_id("", "", f"normalized-place:{normalized_place_id}")
    summary_text = "Google Maps 店家資訊整理"
    rating = candidate.fields.get("rating")
    rating_count = candidate.fields.get("userRatingCount")
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))",
            (f"hoja_legacy_location:{table_name}:{location_id}",),
        )
        cursor.execute(
            sql.SQL("SELECT 1 FROM {} WHERE location_id = %s FOR UPDATE").format(
                sql.Identifier(table_name)
            ),
            (location_id,),
        )
        insert_values = (
            candidate.display_name,
            candidate.address,
            summary_text,
            "不知道",
            "不知道",
            str(candidate.latitude) if candidate.latitude is not None else "Unknown",
            str(candidate.longitude) if candidate.longitude is not None else "Unknown",
            candidate.google_maps_url,
            "google_maps",
            candidate.google_maps_url or "Unknown",
            float(rating) if rating is not None else None,
            int(rating_count) if rating_count is not None else None,
        )
        if cursor.fetchone():
            cursor.execute(
                sql.SQL(
                    """
                    UPDATE {}
                    SET latitude = %s, longtitude = %s,
                        post_url = %s, post_author = %s,
                        gmap_link = %s, google_rating = %s,
                        google_rating_count = %s
                    WHERE location_id = %s
                    """
                ).format(sql.Identifier(table_name)),
                insert_values[5:] + (location_id,),
            )
        else:
            cursor.execute(
                sql.SQL(
                    """
                    INSERT INTO {} (
                        location_id,
                        shop_name, address, conclusion, recomm_dish, contact,
                        latitude, longtitude, post_url, post_author, gmap_link,
                        visit_record, feeling, last_visited_date,
                        google_rating, google_rating_count
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, '', NULL, %s, %s)
                    """
                ).format(sql.Identifier(table_name)),
                (
                    location_id,
                ) + insert_values,
            )
    _sync_master_tags(conn, commit=False)
    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute("SELECT tag_name FROM hoja_search_tags WHERE active = TRUE ORDER BY sort_order ASC")
        all_tags = [str(row.get("tag_name") or "").strip() for row in (cursor.fetchall() or []) if str(row.get("tag_name") or "").strip()]
    matched_tags = _extract_tags_from_text(f"{candidate.display_name} {summary_text}", all_tags)
    _upsert_location_tags(
        conn,
        notebook["notebook_id"],
        candidate.display_name,
        candidate.address,
        matched_tags,
        commit=False,
    )
    return location_id


@app.route("/delete_location", methods=["POST"])
def delete_location():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    notebook_id = payload.get("notebook_id", "")
    shop_name = (payload.get("title") or "").strip()
    address = (payload.get("address") or "").strip()
    if not shop_name:
        return jsonify({"error": "title is required"}), 400

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        table_name = notebook["source_table_name"]
        _ensure_review_table_columns(conn, table_name)
        with conn.cursor() as cursor:
            if address:
                query = sql.SQL(
                    """
                    DELETE FROM {}
                    WHERE shop_name = %s
                      AND COALESCE(BTRIM(address), '') = %s
                    """
                ).format(sql.Identifier(table_name))
                cursor.execute(query, (shop_name, address))
            else:
                query = sql.SQL(
                    """
                    DELETE FROM {}
                    WHERE shop_name = %s
                    """
                ).format(sql.Identifier(table_name))
                cursor.execute(query, (shop_name,))
            deleted_count = cursor.rowcount
        conn.commit()
        return jsonify({"ok": True, "deleted_count": deleted_count})
    except psycopg2.errors.UndefinedTable:
        return jsonify({"ok": True, "deleted_count": 0})
    except Exception as err:
        print(f"Error deleting location for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/mark_as_eaten", methods=["POST"])
def mark_as_eaten():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    notebook_id = payload.get("notebook_id", "")
    shop_name = (payload.get("title") or "").strip()
    address = (payload.get("address") or "").strip()
    rating = payload.get("rating")
    rating_text = (payload.get("rating_text") or "").strip()
    compare_choices = payload.get("compare_choices") or []
    creator = (payload.get("creator") or "").strip()
    post_url = (payload.get("postUrl") or "").strip()

    if not shop_name:
        return jsonify({"error": "title is required"}), 400
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        return jsonify({"error": "rating must be integer"}), 400
    if rating < 1 or rating > 5:
        return jsonify({"error": "rating must be between 1 and 5"}), 400
    if not isinstance(compare_choices, list):
        return jsonify({"error": "compare_choices must be a list"}), 400

    today = date.today()
    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        if notebook.get("notebook_type") != "personal":
            return jsonify({"error": "Group notebook does not support mark_as_eaten"}), 400
        table_name = notebook["source_table_name"]

        _ensure_review_table_columns(conn, table_name)
        _ensure_visit_feedback_table(conn)

        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            if address:
                query = sql.SQL(
                    """
                    WITH matched AS (
                        SELECT
                            COALESCE(MAX(visit_record), 0) AS current_visit_record,
                            MAX(last_visited_date) AS last_visited_date
                        FROM {}
                        WHERE shop_name = %s
                          AND COALESCE(BTRIM(address), '') = %s
                    ),
                    computed AS (
                        SELECT
                            current_visit_record,
                            last_visited_date,
                            CASE
                                WHEN last_visited_date IS NULL OR last_visited_date <> %s THEN TRUE
                                ELSE FALSE
                            END AS incremented,
                            CASE
                                WHEN last_visited_date IS NULL OR last_visited_date <> %s THEN current_visit_record + 1
                                ELSE current_visit_record
                            END AS new_visit_record
                        FROM matched
                    ),
                    updated AS (
                        UPDATE {}
                        SET
                            visit_record = computed.new_visit_record,
                            feeling = %s,
                            last_visited_date = %s
                        FROM computed
                        WHERE shop_name = %s
                          AND COALESCE(BTRIM(address), '') = %s
                        RETURNING 1
                    )
                    SELECT
                        computed.new_visit_record AS visit_record,
                        computed.incremented AS incremented,
                        (SELECT COUNT(*) FROM updated) AS updated_rows
                    FROM computed
                    """
                ).format(sql.Identifier(table_name), sql.Identifier(table_name))
                cursor.execute(
                    query,
                    (shop_name, address, today, today, rating_text, today, shop_name, address),
                )
            else:
                query = sql.SQL(
                    """
                    WITH matched AS (
                        SELECT
                            COALESCE(MAX(visit_record), 0) AS current_visit_record,
                            MAX(last_visited_date) AS last_visited_date
                        FROM {}
                        WHERE shop_name = %s
                    ),
                    computed AS (
                        SELECT
                            current_visit_record,
                            last_visited_date,
                            CASE
                                WHEN last_visited_date IS NULL OR last_visited_date <> %s THEN TRUE
                                ELSE FALSE
                            END AS incremented,
                            CASE
                                WHEN last_visited_date IS NULL OR last_visited_date <> %s THEN current_visit_record + 1
                                ELSE current_visit_record
                            END AS new_visit_record
                        FROM matched
                    ),
                    updated AS (
                        UPDATE {}
                        SET
                            visit_record = computed.new_visit_record,
                            feeling = %s,
                            last_visited_date = %s
                        FROM computed
                        WHERE shop_name = %s
                        RETURNING 1
                    )
                    SELECT
                        computed.new_visit_record AS visit_record,
                        computed.incremented AS incremented,
                        (SELECT COUNT(*) FROM updated) AS updated_rows
                    FROM computed
                    """
                ).format(sql.Identifier(table_name), sql.Identifier(table_name))
                cursor.execute(
                    query,
                    (shop_name, today, today, rating_text, today, shop_name),
                )
            update_result = cursor.fetchone()

            if not update_result or int(update_result.get("updated_rows") or 0) == 0:
                conn.rollback()
                return jsonify({"error": "找不到對應店家"}), 404

            cursor.execute(
                """
                INSERT INTO hoja_visit_feedback (
                    line_user_id, shop_name, shop_id, creator, post_url,
                    rating, rating_text, compare_choices
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    line_user_id,
                    shop_name,
                    _shop_id(line_user_id, shop_name, address),
                    creator,
                    post_url,
                    rating,
                    rating_text,
                    json.dumps(compare_choices, ensure_ascii=False),
                ),
            )

        conn.commit()
        return jsonify(
            {
                "ok": True,
                "visit_record": int(update_result["visit_record"]),
                "incremented": bool(update_result["incremented"]),
            }
        )
    except psycopg2.errors.UndefinedTable:
        return jsonify({"error": "目前沒有可更新的店家資料"}), 404
    except Exception as err:
        print(f"Error marking eaten for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/notebooks", methods=["GET"])
def get_notebooks():
    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401

    conn = None
    try:
        conn = _get_db_connection()
        _upsert_personal_notebook(conn, current_user_id)
        _ensure_notebook_members_table(conn)
        _ensure_notebook_hidden_table(conn)
        rows = authorized_notebooks(conn, current_user_id)

        out = []
        for row in rows:
            item = {key: row.get(key) for key in ("notebook_id", "notebook_name", "notebook_type", "owner_user_id", "owner_group_id")}
            item["display_name"] = _format_notebook_display_name(item.get("notebook_type", ""), item.get("notebook_name", ""))
            out.append(item)

        return jsonify({"notebooks": out})
    except Exception as err:
        print(f"Error fetching notebooks for {current_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/notebooks/switch_current", methods=["POST"])
def switch_current_notebook():
    payload = request.get_json(silent=True) or {}
    line_user_id = str(payload.get("line_user_id") or "").strip()
    notebook_id = str(payload.get("notebook_id") or "").strip()
    keep_personal_backup = payload.get("keep_personal_backup", None)
    chat_context, chat_group_id = _normalize_chat_context(
        payload.get("chat_context", ""),
        payload.get("chat_group_id", ""),
    )

    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400
    if not _is_valid_notebook_id(notebook_id):
        return jsonify({"error": "Valid notebook_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404

        result = _switch_notebook_for_chat_context(
            conn,
            current_user_id=current_user_id,
            notebook=notebook,
            chat_context=chat_context,
            chat_group_id=chat_group_id,
            keep_personal_backup=keep_personal_backup,
        )
        conn.commit()

        current_notebook = result.get("notebook") or notebook
        scope = result.get("chat_context") or "user"
        message = "已切換目前閱讀食記。"
        if scope == "user":
            message = "已同步成貪吃狗個人聊天室的當前食記。"
        elif result.get("created_group_copy"):
            message = "已建立本群可共編的群組食記，並同步成當前食記。"
        else:
            message = "已同步成這個群組聊天室的當前食記。"

        return jsonify(
            {
                "ok": True,
                "chat_context": scope,
                "current_notebook_id": result.get("current_notebook_id") or notebook_id,
                "notebook": current_notebook,
                "message": message,
            }
        )
    except PermissionError as err:
        if conn is not None:
            conn.rollback()
        return jsonify({"error": str(err) or "Forbidden"}), 403
    except ValueError as err:
        if conn is not None:
            conn.rollback()
        if str(err) == "KEEP_PERSONAL_BACKUP_REQUIRED":
            return jsonify({"error": "keep_personal_backup is required"}), 400
        return jsonify({"error": str(err) or "Invalid request"}), 400
    except Exception as err:
        if conn is not None:
            conn.rollback()
        print(f"Error switching current notebook for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/notebooks/create_personal", methods=["POST"])
def create_personal_notebook():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    raw_name = str(payload.get("notebook_name") or "").strip()
    if not raw_name:
        return jsonify({"error": "notebook_name is required"}), 400

    suffix = _safe_table_id(raw_name, prefix="").lower()[:24] or "note"
    notebook_id = f"personal:{current_user_id}:{uuid.uuid4().hex[:8]}"
    table_name = _safe_table_id(f"p_{current_user_id[-6:]}_{suffix}", prefix="")[:63]

    conn = None
    try:
        conn = _get_db_connection()
        _ensure_notebook_registry_table(conn)
        unique_name = _build_unique_notebook_name(conn, current_user_id, raw_name)
        _create_review_table_if_missing(conn, table_name)
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO hoja_notebooks (
                    notebook_id, notebook_name, notebook_type,
                    owner_user_id, source_table_name, created_at, updated_at
                ) VALUES (%s, %s, 'personal', %s, %s, NOW(), NOW())
                """,
                (notebook_id, unique_name, current_user_id, table_name),
            )
        conn.commit()
        return jsonify({
            "ok": True,
            "notebook": {
                "notebook_id": notebook_id,
                "notebook_name": unique_name,
                "notebook_type": "personal",
                "display_name": _format_notebook_display_name("personal", unique_name),
            },
        })
    except Exception as err:
        print(f"Error creating personal notebook for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/notebooks/create_group", methods=["POST"])
def create_group_notebook():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    raw_name = str(payload.get("notebook_name") or "").strip()
    if not raw_name:
        return jsonify({"error": "notebook_name is required"}), 400

    group_id = f"grp_{current_user_id[-6:]}_{uuid.uuid4().hex[:8]}"
    notebook_id = f"group:{group_id}"
    table_name = _safe_table_id(group_id, prefix="g_")[:63]

    conn = None
    try:
        conn = _get_db_connection()
        _ensure_notebook_registry_table(conn)
        _ensure_notebook_members_table(conn)
        unique_name = _build_unique_notebook_name(conn, current_user_id, raw_name)
        _create_review_table_if_missing(conn, table_name)
        _ensure_review_table_columns(conn, table_name)

        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO hoja_notebooks (
                    notebook_id, notebook_name, notebook_type,
                    owner_group_id, source_table_name, created_at, updated_at
                ) VALUES (%s, %s, 'group', %s, %s, NOW(), NOW())
                """,
                (notebook_id, unique_name, group_id, table_name),
            )
            cursor.execute(
                """
                INSERT INTO hoja_notebook_members (notebook_id, line_user_id)
                VALUES (%s, %s)
                ON CONFLICT (notebook_id, line_user_id) DO NOTHING
                """,
                (notebook_id, current_user_id),
            )
        conn.commit()
        return jsonify({
            "ok": True,
            "notebook": {
                "notebook_id": notebook_id,
                "notebook_name": unique_name,
                "notebook_type": "group",
                "display_name": _format_notebook_display_name("group", unique_name),
            },
        })
    except Exception as err:
        print(f"Error creating group notebook for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/notebooks/rename", methods=["POST"])
def rename_notebook():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    notebook_id = str(payload.get("notebook_id") or "").strip()
    new_name = str(payload.get("new_name") or "").strip()
    if not _is_valid_notebook_id(notebook_id):
        return jsonify({"error": "notebook_id is invalid"}), 400
    if not new_name:
        return jsonify({"error": "new_name is required"}), 400

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404

        if notebook.get("notebook_type") == "personal" and notebook.get("owner_user_id") != current_user_id:
            return jsonify({"error": "Forbidden"}), 403

        with conn.cursor() as cursor:
            cursor.execute(
                "UPDATE hoja_notebooks SET notebook_name = %s, updated_at = NOW() WHERE notebook_id = %s",
                (new_name, notebook_id),
            )
        conn.commit()
        return jsonify({
            "ok": True,
            "notebook_id": notebook_id,
            "notebook_name": new_name,
            "display_name": _format_notebook_display_name(notebook.get("notebook_type", ""), new_name),
        })
    except Exception as err:
        print(f"Error renaming notebook for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/notebooks/duplicate", methods=["POST"])
def duplicate_notebook():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    notebook_id = str(payload.get("notebook_id") or "").strip()
    target_type = str(payload.get("target_type") or "personal").strip().lower()
    if target_type not in {"personal", "group"}:
        target_type = "personal"

    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    conn = None
    try:
        conn = _get_db_connection()
        source_notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not source_notebook:
            return jsonify({"error": "Notebook not found"}), 404

        base_name = str(source_notebook.get("notebook_name") or "食記").strip() or "食記"
        unique_name = _build_unique_notebook_name(conn, current_user_id, base_name)
        suffix = _safe_table_id(unique_name, prefix="").lower()[:24] or "copy"

        _ensure_notebook_registry_table(conn)
        if target_type == "group":
            _ensure_notebook_members_table(conn)
            group_id = f"grp_{current_user_id[-6:]}_{uuid.uuid4().hex[:8]}"
            new_notebook_id = f"group:{group_id}"
            new_table_name = _safe_table_id(group_id, prefix="g_")[:63]
            _create_review_table_if_missing(conn, new_table_name)
            _ensure_review_table_columns(conn, new_table_name)
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO hoja_notebooks (
                        notebook_id, notebook_name, notebook_type,
                        owner_group_id, source_table_name, created_at, updated_at
                    ) VALUES (%s, %s, 'group', %s, %s, NOW(), NOW())
                    """,
                    (new_notebook_id, unique_name, group_id, new_table_name),
                )
                cursor.execute(
                    """
                    INSERT INTO hoja_notebook_members (notebook_id, line_user_id)
                    VALUES (%s, %s)
                    ON CONFLICT (notebook_id, line_user_id) DO NOTHING
                    """,
                    (new_notebook_id, current_user_id),
                )
            notebook_type_out = "group"
        else:
            new_notebook_id = f"personal:{current_user_id}:{uuid.uuid4().hex[:8]}"
            new_table_name = _safe_table_id(f"p_{current_user_id[-6:]}_{suffix}", prefix="")[:63]
            _create_review_table_if_missing(conn, new_table_name)
            _ensure_review_table_columns(conn, new_table_name)
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO hoja_notebooks (
                        notebook_id, notebook_name, notebook_type,
                        owner_user_id, source_table_name, created_at, updated_at
                    ) VALUES (%s, %s, 'personal', %s, %s, NOW(), NOW())
                    """,
                    (new_notebook_id, unique_name, current_user_id, new_table_name),
                )
            notebook_type_out = "personal"

        _copy_notebook_rows(conn, source_notebook["source_table_name"], new_table_name)
        conn.commit()
        return jsonify({
            "ok": True,
            "notebook": {
                "notebook_id": new_notebook_id,
                "notebook_name": unique_name,
                "notebook_type": notebook_type_out,
                "display_name": _format_notebook_display_name(notebook_type_out, unique_name),
            },
        })
    except Exception as err:
        print(f"Error duplicating notebook for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/notebooks/delete", methods=["POST"])
def delete_notebook():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    notebook_id = str(payload.get("notebook_id") or "").strip()

    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404

        _ensure_notebook_hidden_table(conn)
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO hoja_notebook_hidden (notebook_id, line_user_id)
                VALUES (%s, %s)
                ON CONFLICT (notebook_id, line_user_id) DO NOTHING
                """,
                (notebook_id, current_user_id),
            )
        conn.commit()
        return jsonify({"ok": True, "hidden_notebook_id": notebook_id})
    except Exception as err:
        print(f"Error deleting notebook for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


def _build_notebook_csv_response(current_user_id: str, line_user_id: str, notebook_id: str, exclude_downranked_raw):
    exclude_downranked = set()
    if isinstance(exclude_downranked_raw, list):
        for item in exclude_downranked_raw:
            if not isinstance(item, dict):
                continue
            shop_name = str(item.get("shop_name") or "").strip()
            address = str(item.get("address") or "").strip()
            if not shop_name:
                continue
            exclude_downranked.add((shop_name, address))

    conn = None
    try:
        import csv
        import io

        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404

        table_name = notebook.get("source_table_name")
        _ensure_review_table_columns(conn, table_name)
        columns = _table_columns(conn, table_name)

        conclusion_expr = sql.SQL("''::TEXT")
        if "conclusion" in columns:
            conclusion_expr = sql.SQL("COALESCE(NULLIF(BTRIM(t.conclusion), ''), '')")

        recomm_dish_expr = sql.SQL("''::TEXT")
        if "recomm_dish" in columns:
            recomm_dish_expr = sql.SQL("COALESCE(NULLIF(BTRIM(t.recomm_dish), ''), '')")

        gmap_expr = sql.SQL("''::TEXT")
        if "gmap_link" in columns:
            gmap_expr = sql.SQL("COALESCE(NULLIF(BTRIM(t.gmap_link), ''), '')")

        order_id_clause = sql.SQL("")
        if "id" in columns:
            order_id_clause = sql.SQL(", t.id DESC")

        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                sql.SQL(
                    """
                    SELECT DISTINCT ON (t.shop_name, COALESCE(BTRIM(t.address), ''))
                        COALESCE(NULLIF(BTRIM(t.shop_name), ''), '') AS shop_name,
                        COALESCE(NULLIF(BTRIM(t.address), ''), '') AS address,
                        {conclusion_expr} AS conclusion,
                        {recomm_dish_expr} AS recomm_dish,
                        {gmap_expr} AS gmap_link
                    FROM {} t
                    WHERE COALESCE(NULLIF(BTRIM(t.shop_name), ''), '') <> ''
                    ORDER BY
                        t.shop_name,
                        COALESCE(BTRIM(t.address), ''),
                        ({gmap_expr} = '')
                        {order_id_clause}
                    """
                ).format(
                    sql.Identifier(table_name),
                    conclusion_expr=conclusion_expr,
                    recomm_dish_expr=recomm_dish_expr,
                    gmap_expr=gmap_expr,
                    order_id_clause=order_id_clause,
                )
            )
            rows = cursor.fetchall() or []

        output = io.StringIO()
        writer = csv.writer(output)
        # Google My Maps import-friendly header names.
        writer.writerow([
            "Name",
            "Address",
            "Description",
            "Google Maps URL",
        ])

        for r in rows:
            shop_name = str(r.get("shop_name") or "").strip()
            address = str(r.get("address") or "").strip()
            if (shop_name, address) in exclude_downranked:
                continue
            desc = " / ".join(
                [part for part in [str(r.get("conclusion") or "").strip(), str(r.get("recomm_dish") or "").strip()] if part]
            )
            writer.writerow([
                shop_name,
                address,
                desc,
                r.get("gmap_link") or "",
            ])

        notebook_name = str(notebook.get("notebook_name") or "hoja").strip() or "hoja"
        safe_name = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "_", notebook_name).strip("_") or "hoja"
        filename = f"{safe_name}_food_notes_simple.csv"

        csv_text = output.getvalue()
        return Response(
            "\ufeff" + csv_text,
            mimetype="application/octet-stream",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    except Exception as err:
        print(f"Error exporting csv for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/notebooks/export_to_sheets", methods=["POST"])
def export_notebook_to_sheets():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    notebook_id = str(payload.get("notebook_id") or "").strip()
    exclude_downranked = payload.get("exclude_downranked") or []

    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        notebook_id = notebook["notebook_id"]
        pref = _get_or_create_user_preferences(conn, line_user_id) or {}
        refresh_token = str(pref.get("google_refresh_token") or "").strip()
        if not refresh_token:
            return jsonify({"error": "Google not linked", "need_google_bind": True, "bind_url": _app_path("/u/google/bind")}), 409

        access_token = _google_access_token_from_refresh_token(refresh_token)

        # Reuse CSV generator data path by producing a temporary signed URL for IMPORTDATA.
        exp = int(time.time()) + 24 * 60 * 60
        token = _build_csv_export_token(
            {
                "line_user_id": line_user_id,
                "notebook_id": notebook_id,
                "exclude_downranked": exclude_downranked,
                "exp": exp,
            }
        )
        csv_url = f"{_external_base_url()}/notebooks/export_csv_signed?token={quote(token)}"

        title = f"Hoja_{date.today().isoformat()}"
        create_resp = requests.post(
            "https://sheets.googleapis.com/v4/spreadsheets",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json={"properties": {"title": title}},
            timeout=20,
        )
        if create_resp.status_code not in (200, 201):
            return jsonify({"error": f"Create sheet failed: {create_resp.text[:200]}"}), 500
        sheet_payload = create_resp.json() or {}
        spreadsheet_id = sheet_payload.get("spreadsheetId")
        spreadsheet_url = sheet_payload.get("spreadsheetUrl")
        if not spreadsheet_id:
            return jsonify({"error": "Create sheet missing spreadsheetId"}), 500

        formula = f'=IMPORTDATA("{csv_url}")'
        update_resp = requests.put(
            f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}/values/A1?valueInputOption=USER_ENTERED",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json={"range": "A1", "majorDimension": "ROWS", "values": [[formula]]},
            timeout=20,
        )
        if update_resp.status_code not in (200, 201):
            return jsonify({"error": f"Write formula failed: {update_resp.text[:200]}"}), 500

        return jsonify({"ok": True, "spreadsheet_url": spreadsheet_url, "spreadsheet_id": spreadsheet_id})
    except Exception as err:
        print(f"Error export_to_sheets for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/notebooks/export_csv", methods=["GET", "POST"])
def export_notebook_csv():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        if request.method == "GET":
            payload = request.args.to_dict(flat=True)
        else:
            payload = request.form.to_dict(flat=True)

    if "exclude_downranked" in payload and isinstance(payload.get("exclude_downranked"), str):
        try:
            payload["exclude_downranked"] = json.loads(payload.get("exclude_downranked") or "[]")
        except Exception:
            payload["exclude_downranked"] = []

    line_user_id = payload.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    notebook_id = str(payload.get("notebook_id") or "").strip()
    exclude_downranked_raw = payload.get("exclude_downranked") or []
    return _build_notebook_csv_response(
        current_user_id=current_user_id,
        line_user_id=line_user_id,
        notebook_id=notebook_id,
        exclude_downranked_raw=exclude_downranked_raw,
    )


@app.route("/notebooks/export_csv_to_sheets", methods=["GET"])
def export_notebook_csv_to_sheets():
    line_user_id = request.args.get("line_user_id", "")
    notebook_id = request.args.get("notebook_id", "")
    exclude_downranked_text = request.args.get("exclude_downranked", "[]")

    if not _is_valid_user_id(line_user_id):
        return "Invalid LINE user id", 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return "LINE login required", 401
    if current_user_id != line_user_id:
        return "Forbidden", 403

    conn = _get_db_connection()
    try:
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return "食記不存在或沒有存取權限", 404
        notebook_id = notebook["notebook_id"]
    finally:
        conn.close()

    try:
        exclude_downranked = json.loads(exclude_downranked_text or "[]")
        if not isinstance(exclude_downranked, list):
            exclude_downranked = []
    except Exception:
        exclude_downranked = []

    expires_at = int(time.time()) + 24 * 60 * 60
    token = _build_csv_export_token(
        {
            "line_user_id": line_user_id,
            "notebook_id": notebook_id,
            "exclude_downranked": exclude_downranked,
            "exp": expires_at,
        }
    )
    dl_url = f"/notebooks/export_csv_signed?token={quote(token)}"
    full_dl_url = f"{_external_base_url()}{dl_url}"
    sheets_url = "https://docs.google.com/spreadsheets/create?usp=sheets_web"
    formula = f'=IMPORTDATA("{full_dl_url}")'

    html = f"""
<!doctype html>
<html lang='zh-Hant'>
<head>
  <meta charset='utf-8'>
  <meta name='viewport' content='width=device-width,initial-scale=1'>
  <title>前往 Google Sheets</title>
  <style>
    body {{ font-family: -apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif; margin:0; background:#f7f2ea; color:#3d3124; }}
    .wrap {{ max-width:560px; margin:0 auto; padding:20px; }}
    .card {{ background:#fff9f0; border:1px solid #d9c7af; border-radius:14px; padding:16px; }}
    .btn {{ display:block; width:100%; box-sizing:border-box; margin-top:10px; text-align:center; text-decoration:none; padding:12px; border-radius:10px; border:1px solid #b6936e; background:#ecd0b0; color:#3f2f20; font-weight:700; }}
    .code {{ margin-top:10px; padding:10px; background:#fff; border:1px dashed #c9b095; border-radius:8px; font-size:12px; word-break:break-all; }}
  </style>
</head>
<body>
  <div class='wrap'>
    <div class='card'>
      <h2 style='margin:0 0 8px 0;'>CSV 已產生（不會先存到你的雲端硬碟）</h2>
      <a class='btn' href='{_app_path(dl_url)}'>步驟 1：先下載 CSV</a>
      <a class='btn' href='{sheets_url}'>步驟 2：開啟 Google Sheets 建立新試算表</a>
      <div>在新試算表 A1 貼上這行可自動匯入：</div>
      <div class='code' id='formula'>{formula}</div>
      <button class='btn' onclick='navigator.clipboard && navigator.clipboard.writeText(document.getElementById("formula").innerText)'>複製 IMPORTDATA 公式</button>
      <div class='code'>若看到「找不到檔案」，代表你是用「開啟檔案」方式，請改用上面步驟先下載再新建試算表。</div>
    </div>
  </div>
</body>
</html>
"""
    return Response(html, mimetype="text/html; charset=utf-8")


@app.route("/notebooks/export_csv_portal", methods=["GET"])
def export_notebook_csv_portal():
    line_user_id = request.args.get("line_user_id", "")
    notebook_id = request.args.get("notebook_id", "")
    exclude_downranked_text = request.args.get("exclude_downranked", "[]")

    if not _is_valid_user_id(line_user_id):
        return "Invalid LINE user id", 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return "LINE login required", 401
    if current_user_id != line_user_id:
        return "Forbidden", 403

    conn = _get_db_connection()
    try:
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return "食記不存在或沒有存取權限", 404
        notebook_id = notebook["notebook_id"]
    finally:
        conn.close()

    try:
        exclude_downranked = json.loads(exclude_downranked_text or "[]")
        if not isinstance(exclude_downranked, list):
            exclude_downranked = []
    except Exception:
        exclude_downranked = []

    expires_at = int(time.time()) + 24 * 60 * 60
    token = _build_csv_export_token(
        {
            "line_user_id": line_user_id,
            "notebook_id": notebook_id,
            "exclude_downranked": exclude_downranked,
            "exp": expires_at,
        }
    )
    dl_url = f"/notebooks/export_csv_signed?token={quote(token)}"
    full_dl_url = f"{_external_base_url()}{dl_url}"

    html = f"""
<!doctype html>
<html lang='zh-Hant'>
<head>
  <meta charset='utf-8'>
  <meta name='viewport' content='width=device-width,initial-scale=1'>
  <title>CSV 匯出</title>
  <style>
    body {{ font-family: -apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif; margin: 0; background:#f7f2ea; color:#3d3124; }}
    .wrap {{ max-width:520px; margin:0 auto; padding:20px; }}
    .card {{ background:#fff9f0; border:1px solid #d9c7af; border-radius:14px; padding:16px; }}
    .btn {{ display:block; width:100%; box-sizing:border-box; margin-top:10px; text-align:center; text-decoration:none; padding:12px; border-radius:10px; border:1px solid #b6936e; background:#ecd0b0; color:#3f2f20; font-weight:700; }}
    .hint {{ color:#6b5844; font-size:13px; margin-top:10px; line-height:1.5; }}
    .url {{ margin-top:8px; font-size:12px; color:#7a6652; word-break:break-all; }}
  </style>
</head>
<body>
  <div class='wrap'>
    <div class='card'>
      <h2 style='margin:0 0 8px 0;'>CSV 已準備好</h2>
      <a class='btn' href='{_app_path(dl_url)}'>下載 CSV（建議）</a>
      <a class='btn' href='https://www.google.com/maps/d/' target='_blank' rel='noopener'>開啟 Google My Maps</a>
      <button class='btn' onclick='navigator.clipboard && navigator.clipboard.writeText("{full_dl_url}")'>複製下載連結</button>
      <div class='hint'>若 LINE 內建瀏覽器仍卡住，請按右上角「在 Safari 開啟」後再點下載。</div>
      <div class='url'>{full_dl_url}</div>
    </div>
  </div>
</body>
</html>
"""
    return Response(html, mimetype="text/html; charset=utf-8")


@app.route("/notebooks/export_csv_signed", methods=["GET"])
def export_notebook_csv_signed():
    token = request.args.get("token", "")
    if not token:
        return jsonify({"error": "Missing token"}), 400

    payload = _parse_csv_export_token(token)
    if not payload:
        return jsonify({"error": "Invalid token"}), 400

    try:
        exp = int(payload.get("exp") or 0)
    except (TypeError, ValueError):
        exp = 0
    now_ts = int(time.time())
    if exp <= now_ts:
        return jsonify({"error": "Token expired"}), 410

    line_user_id = str(payload.get("line_user_id") or "")
    notebook_id = str(payload.get("notebook_id") or "")
    exclude_downranked_raw = payload.get("exclude_downranked") or []

    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Invalid token payload"}), 400

    return _build_notebook_csv_response(
        current_user_id=line_user_id,
        line_user_id=line_user_id,
        notebook_id=notebook_id,
        exclude_downranked_raw=exclude_downranked_raw,
    )


@app.route("/notebooks/export_google_maps", methods=["POST"])
def export_google_maps_payload():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    notebook_id = str(payload.get("notebook_id") or "").strip()
    mode = str(payload.get("mode") or "existing").strip().lower()

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        table_name = notebook.get("source_table_name")
        _ensure_review_table_columns(conn, table_name)

        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                sql.SQL(
                    """
                    SELECT DISTINCT ON (shop_name, COALESCE(BTRIM(address), ''))
                        shop_name,
                        COALESCE(NULLIF(BTRIM(address), ''), '') AS address,
                        COALESCE(NULLIF(BTRIM(gmap_link), ''), '') AS gmap_link
                    FROM {}
                    ORDER BY shop_name, COALESCE(BTRIM(address), ''), (COALESCE(NULLIF(BTRIM(gmap_link), ''), '') = '')
                    """
                ).format(sql.Identifier(table_name))
            )
            rows = cursor.fetchall()

        lines = ["Name,Address,Google Maps URL"]
        for r in rows:
            name = str(r.get("shop_name") or "").replace('"', '""')
            addr = str(r.get("address") or "").replace('"', '""')
            link = str(r.get("gmap_link") or "").replace('"', '""')
            lines.append(f'"{name}","{addr}","{link}"')

        csv_text = "\n".join(lines)
        if mode == "new":
            hint = "建議貼到 Google My Maps 建立新清單（https://www.google.com/maps/d/）。"
        else:
            hint = "建議開啟 Google Maps 已儲存清單（https://www.google.com/maps/saved）並批次貼上地標。"

        return jsonify({"ok": True, "count": len(rows), "csv": csv_text, "hint": hint})
    except Exception as err:
        print(f"Error building export for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/toggle_vote", methods=["POST"])
def toggle_vote():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    notebook_id = payload.get("notebook_id", "")
    shop_name = (payload.get("title") or "").strip()
    address = (payload.get("address") or "").strip()
    if not shop_name:
        return jsonify({"error": "title is required"}), 400

    conn = None
    try:
        conn = _get_db_connection()
        notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not notebook:
            return jsonify({"error": "Notebook not found"}), 404
        if notebook.get("notebook_type") != "group":
            return jsonify({"error": "Only group notebook supports voting"}), 400

        group_id = notebook.get("owner_group_id") or ""
        _ensure_group_votes_table(conn)

        with conn.cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM hoja_group_votes
                WHERE group_id = %s
                  AND shop_name = %s
                  AND address = %s
                  AND voter_user_id = %s
                """,
                (group_id, shop_name, address, current_user_id),
            )
            removed = cursor.rowcount
            if removed == 0:
                cursor.execute(
                    """
                    INSERT INTO hoja_group_votes (group_id, shop_name, address, voter_user_id)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (group_id, shop_name, address, voter_user_id) DO NOTHING
                    """,
                    (group_id, shop_name, address, current_user_id),
                )
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM hoja_group_votes WHERE group_id = %s AND shop_name = %s AND address = %s",
                (group_id, shop_name, address),
            )
            vote_count = int(cursor.fetchone()[0])
        conn.commit()
        return jsonify({"ok": True, "voted": removed == 0, "voteCount": vote_count})
    except Exception as err:
        print(f"Error toggling vote for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/copy_to_notebook", methods=["POST"])
def copy_to_notebook():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    source_notebook_id = payload.get("source_notebook_id", "")
    target_notebook_id = payload.get("target_notebook_id", "")
    shop_name = (payload.get("title") or "").strip()
    address = (payload.get("address") or "").strip()
    if not shop_name:
        return jsonify({"error": "title is required"}), 400

    conn = None
    try:
        conn = _get_db_connection()
        source_notebook = _resolve_notebook(conn, current_user_id, source_notebook_id)
        target_notebook = _resolve_notebook(conn, current_user_id, target_notebook_id)
        if not source_notebook or not target_notebook:
            return jsonify({"error": "Notebook not found"}), 404

        source_table = source_notebook["source_table_name"]
        target_table = target_notebook["source_table_name"]
        _ensure_review_table_columns(conn, source_table)
        _ensure_review_table_columns(conn, target_table)

        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                sql.SQL(
                    """
                    SELECT shop_name, address, conclusion, recomm_dish, contact, latitude, longtitude, post_url, post_author, gmap_link
                    FROM {}
                    WHERE shop_name = %s
                      AND COALESCE(BTRIM(address), '') = %s
                    ORDER BY COALESCE(NULLIF(BTRIM(gmap_link), ''), ''), COALESCE(NULLIF(BTRIM(post_url), ''), '')
                    LIMIT 1
                    """
                ).format(sql.Identifier(source_table)),
                (shop_name, address),
            )
            row = cursor.fetchone()
            if not row:
                return jsonify({"error": "Source restaurant not found"}), 404

            cursor.execute(
                sql.SQL(
                    """
                    INSERT INTO {} (shop_name, address, conclusion, recomm_dish, contact, latitude, longtitude, post_url, post_author, gmap_link)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """
                ).format(sql.Identifier(target_table)),
                (
                    row.get("shop_name", ""),
                    row.get("address", ""),
                    row.get("conclusion", ""),
                    row.get("recomm_dish", ""),
                    row.get("contact", ""),
                    row.get("latitude", "Unknown"),
                    row.get("longtitude", "Unknown"),
                    row.get("post_url", ""),
                    row.get("post_author", ""),
                    row.get("gmap_link", ""),
                ),
            )
        conn.commit()
        return jsonify({"ok": True})
    except Exception as err:
        print(f"Error copying location for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/notebooks/create_share_link", methods=["POST"])
def create_share_link():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    notebook_id = str(payload.get("notebook_id") or "").strip()
    mode = str(payload.get("mode") or "").strip().lower()
    if mode not in {"copy", "collab"}:
        return jsonify({"error": "mode must be copy or collab"}), 400

    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    conn = None
    try:
        conn = _get_db_connection()
        _ensure_notebook_shares_table(conn)
        _ensure_notebook_members_table(conn)

        source_notebook = _resolve_notebook(conn, current_user_id, notebook_id)
        if not source_notebook:
            return jsonify({"error": "Notebook not found"}), 404

        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT token, target_notebook_id
                FROM hoja_notebook_shares
                WHERE owner_user_id = %s
                  AND source_notebook_id = %s
                  AND mode = %s
                  AND active = TRUE
                ORDER BY created_at ASC
                LIMIT 1
                """,
                (current_user_id, notebook_id, mode),
            )
            existed = cur.fetchone()

        if existed and existed.get("token"):
            share_url = f"{_external_base_url()}/u/s/{existed['token']}"
            return jsonify({"ok": True, "mode": mode, "share_url": share_url, "permanent": True})

        target_notebook_id = None
        if mode == "collab":
            target_notebook_id = f"group:share:{uuid.uuid4().hex[:12]}"
            group_id = target_notebook_id.split(":", 1)[1]
            target_table = _safe_table_id(group_id, prefix="g_")[:63]
            _create_review_table_if_missing(conn, target_table)
            _ensure_review_table_columns(conn, target_table)

            with conn.cursor() as cur:
                collab_name = _build_unique_notebook_name(
                    conn,
                    current_user_id,
                    f"共編｜{source_notebook.get('notebook_name') or '食記'}",
                )
                cur.execute(
                    """
                    INSERT INTO hoja_notebooks (
                        notebook_id, notebook_name, notebook_type,
                        owner_group_id, source_table_name, created_at, updated_at
                    ) VALUES (%s, %s, 'group', %s, %s, NOW(), NOW())
                    """,
                    (
                        target_notebook_id,
                        collab_name,
                        group_id,
                        target_table,
                    ),
                )
                cur.execute(
                    """
                    INSERT INTO hoja_notebook_members (notebook_id, line_user_id)
                    VALUES (%s, %s)
                    ON CONFLICT (notebook_id, line_user_id) DO NOTHING
                    """,
                    (target_notebook_id, current_user_id),
                )
            _copy_notebook_rows(conn, source_notebook["source_table_name"], target_table)

        token = secrets.token_urlsafe(16)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hoja_notebook_shares (
                    token, owner_user_id, source_notebook_id, mode, target_notebook_id, active, created_at
                ) VALUES (%s, %s, %s, %s, %s, TRUE, NOW())
                """,
                (token, current_user_id, notebook_id, mode, target_notebook_id),
            )
        conn.commit()
        share_url = f"{_external_base_url()}/u/s/{token}"
        return jsonify({"ok": True, "mode": mode, "share_url": share_url, "permanent": True})
    except Exception as err:
        print(f"Error creating share link for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/u/s/<token>")
@app.route("/s/<token>")
def consume_share_link(token):
    current_user_id = _current_user_id()
    if not current_user_id:
        return redirect(url_for("line_redirect", next=f"/s/{token}"), code=302)

    conn = None
    try:
        conn = _get_db_connection()
        _ensure_notebook_shares_table(conn)
        _ensure_notebook_members_table(conn)

        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT token, owner_user_id, source_notebook_id, mode, target_notebook_id, active
                FROM hoja_notebook_shares
                WHERE token = %s
                """,
                (token,),
            )
            share = cur.fetchone()
        if not share or not share.get("active"):
            return "分享連結無效或已失效", 404

        if current_user_id == share.get("owner_user_id"):
            return redirect(HOJA_INTRO_URL, code=302)

        mode = share.get("mode")
        if mode == "copy":
            source_notebook = _resolve_notebook(conn, share.get("owner_user_id"), share.get("source_notebook_id"))
            if not source_notebook:
                return "來源食記不存在", 404
            source_name = str(source_notebook.get('notebook_name') or '食記').strip() or '食記'
            raw_name = _build_unique_notebook_name(conn, current_user_id, source_name)
            suffix = _safe_table_id(raw_name, prefix="").lower()[:24] or "copy"
            new_notebook_id = f"personal:{current_user_id}:{uuid.uuid4().hex[:8]}"
            new_table_name = _safe_table_id(f"p_{current_user_id[-6:]}_{suffix}", prefix="")[:63]
            _create_review_table_if_missing(conn, new_table_name)
            _ensure_review_table_columns(conn, new_table_name)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO hoja_notebooks (
                        notebook_id, notebook_name, notebook_type,
                        owner_user_id, source_table_name, created_at, updated_at
                    ) VALUES (%s, %s, 'personal', %s, %s, NOW(), NOW())
                    """,
                    (new_notebook_id, raw_name, current_user_id, new_table_name),
                )
            _copy_notebook_rows(conn, source_notebook["source_table_name"], new_table_name)
            return redirect(_build_user_map_url(current_user_id, DEFAULT_FALLBACK_LAT, DEFAULT_FALLBACK_LNG, notebook_id=new_notebook_id), code=302)

        if mode == "collab":
            target_notebook_id = str(share.get("target_notebook_id") or "")
            if not _is_valid_notebook_id(target_notebook_id):
                return "共編食記不存在", 404
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM hoja_notebooks WHERE notebook_id=%s AND notebook_type='group'", (target_notebook_id,))
                if not cur.fetchone():
                    return "共編食記不存在", 404
            grant_member(conn, target_notebook_id, current_user_id, "share_link")
            conn.commit()
            return redirect(_build_user_map_url(current_user_id, DEFAULT_FALLBACK_LAT, DEFAULT_FALLBACK_LNG, notebook_id=target_notebook_id), code=302)

        return "分享模式錯誤", 400
    except Exception as err:
        print(f"Error consuming share link: {err}")
        return "Internal server error", 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/user_last_location", methods=["POST"])
def user_last_location():
    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    lat = payload.get("lat")
    lng = payload.get("lng")
    try:
        lat = float(lat)
        lng = float(lng)
    except (TypeError, ValueError):
        return jsonify({"error": "lat/lng must be float"}), 400

    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return jsonify({"error": "lat/lng out of range"}), 400

    conn = None
    try:
        conn = _get_db_connection()
        _ensure_user_preferences_table(conn)
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO hoja_user_preferences (
                    line_user_id, review_table_name, max_distance_km,
                    last_center_lat, last_center_lng, created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, NOW(), NOW())
                ON CONFLICT (line_user_id)
                DO UPDATE SET
                    last_center_lat = EXCLUDED.last_center_lat,
                    last_center_lng = EXCLUDED.last_center_lng,
                    updated_at = NOW()
                """,
                (line_user_id, line_user_id, DEFAULT_MAX_DISTANCE_KM, lat, lng),
            )
        conn.commit()
        return jsonify({"ok": True, "lat": lat, "lng": lng})
    except Exception as err:
        print(f"Error updating last location for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()


@app.route("/user_preferences", methods=["GET", "POST"])
def user_preferences():
    if request.method == "GET":
        line_user_id = request.args.get("line_user_id", "")
        if not _is_valid_user_id(line_user_id):
            return jsonify({"error": "Valid line_user_id is required"}), 400

        current_user_id = _current_user_id()
        if not current_user_id:
            return jsonify({"error": "LINE login required"}), 401
        if current_user_id != line_user_id:
            return jsonify({"error": "Forbidden"}), 403

        conn = None
        try:
            conn = _get_db_connection()
            pref = _get_or_create_user_preferences(conn, line_user_id) or {}
            return jsonify(
                {
                    "line_user_id": line_user_id,
                    "account_name": pref.get("account_name"),
                    "account_password": pref.get("account_password"),
                    "review_table_name": pref.get("review_table_name") or line_user_id,
                    "concern_points": pref.get("concern_points"),
                    "max_distance_km": pref.get("max_distance_km"),
                }
            )
        except Exception as err:
            print(f"Error reading user preferences for {line_user_id}: {err}")
            return jsonify({"error": "Internal server error"}), 500
        finally:
            if conn is not None:
                conn.close()

    payload = request.get_json(silent=True) or {}
    line_user_id = payload.get("line_user_id", "")
    if not _is_valid_user_id(line_user_id):
        return jsonify({"error": "Valid line_user_id is required"}), 400

    current_user_id = _current_user_id()
    if not current_user_id:
        return jsonify({"error": "LINE login required"}), 401
    if current_user_id != line_user_id:
        return jsonify({"error": "Forbidden"}), 403

    try:
        max_distance_km = _normalize_max_distance_km(payload.get("max_distance_km"))
    except ValueError as err:
        return jsonify({"error": str(err)}), 400

    account_name = (payload.get("account_name") or "").strip() or None
    account_password = (payload.get("account_password") or "").strip() or None
    concern_points = (payload.get("concern_points") or "").strip() or None

    conn = None
    try:
        conn = _get_db_connection()
        _ensure_user_preferences_table(conn)
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO hoja_user_preferences (
                    line_user_id, account_name, account_password, concern_points,
                    review_table_name, max_distance_km, created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, NOW(), NOW())
                ON CONFLICT (line_user_id)
                DO UPDATE SET
                    account_name = COALESCE(EXCLUDED.account_name, hoja_user_preferences.account_name),
                    account_password = COALESCE(EXCLUDED.account_password, hoja_user_preferences.account_password),
                    concern_points = COALESCE(EXCLUDED.concern_points, hoja_user_preferences.concern_points),
                    max_distance_km = EXCLUDED.max_distance_km,
                    review_table_name = COALESCE(hoja_user_preferences.review_table_name, EXCLUDED.review_table_name),
                    updated_at = NOW()
                """,
                (line_user_id, account_name, account_password, concern_points, line_user_id, max_distance_km),
            )
        conn.commit()
        return jsonify({"ok": True, "line_user_id": line_user_id, "max_distance_km": max_distance_km, "concern_points": concern_points})
    except Exception as err:
        print(f"Error updating user preferences for {line_user_id}: {err}")
        return jsonify({"error": "Internal server error"}), 500
    finally:
        if conn is not None:
            conn.close()



def _get_all_user_summary_data(conn):
    _ensure_user_preferences_table(conn)
    _ensure_notebook_registry_table(conn)

    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(
            """
            SELECT line_user_id, account_name
            FROM hoja_user_preferences
            ORDER BY line_user_id ASC
            """
        )
        all_users_prefs = cursor.fetchall() or []

    leaderboard_data = []
    for user_pref in all_users_prefs:
        line_user_id = user_pref["line_user_id"]
        account_name = str(user_pref.get("account_name") or "").strip()

        # Calculate dog_food (number of valid posts in personal notebook)
        dog_food = 0
        personal_notebook_id = f"personal:{line_user_id}"
        with conn.cursor() as cursor_inner: # Use a new cursor for inner queries
            cursor_inner.execute(
                """
                SELECT source_table_name FROM hoja_notebooks
                WHERE notebook_id = %s AND notebook_type = 'personal'
                """,
                (personal_notebook_id,)
            )
            notebook_row = cursor_inner.fetchone()
            if notebook_row:
                table_name = notebook_row[0]
                try:
                    cursor_inner.execute(
                        sql.SQL("SELECT COUNT(*) FROM {} WHERE COALESCE(NULLIF(BTRIM(post_url), ''), NULL) IS NOT NULL").format(
                            sql.Identifier(table_name)
                        )
                    )
                    dog_food = int(cursor_inner.fetchone()[0] or 0)
                except psycopg2.errors.UndefinedTable:
                    # Table might not exist yet for new users, treat as 0
                    pass
                except Exception as e:
                    print(f"Error counting dog_food for {line_user_id} in {table_name}: {e}")
        
        # Determine display name: prioritize account_name, then truncated user ID
        display_name = account_name
        if not display_name:
            display_name = f"匿名用戶 {line_user_id[-6:]}"

        # Calculate hoja_level
        hoja_level = max(1, min(5, 1 + (dog_food // 10)))

        leaderboard_data.append({
            "line_user_id": line_user_id,
            "display_name": display_name,
            "dog_food": dog_food,
            "hoja_level": hoja_level,
        })
    
    # Sort by level descending, then dog_food descending
    leaderboard_data.sort(key=lambda x: (x["hoja_level"], x["dog_food"]), reverse=True)
    return leaderboard_data


@app.route("/api/leaderboard")
def api_leaderboard():
    return jsonify({"ok": False, "error": "Leaderboard is temporarily disabled"}), 503


@app.route("/u/leaderboard")
def leaderboard_page():
    return "Leaderboard is temporarily disabled", 404


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "7000"))
    debug = os.environ.get("HOJA_DEV_RELOAD", "").strip() in {"1", "true", "True", "yes", "on"} or os.environ.get(
        "FLASK_DEBUG", ""
    ).strip() in {"1", "true", "True", "yes", "on"}
    app.run(host="0.0.0.0", port=port, debug=debug, use_reloader=debug)
