import json
import os
from env_loader import required_secret
import random
import re

import psycopg2
from psycopg2 import sql
from linebot.models import FlexSendMessage, TextSendMessage

from notebook_access import require_access
from mypsdb import DatabaseManager
from web_links import web_url

FLEX_COLOR_BG = "#FFF7EC"
FLEX_COLOR_TEXT = "#3D3124"
FLEX_COLOR_SUBTEXT = "#6A5A45"
FLEX_COLOR_PRIMARY = "#557A54"
FLEX_COLOR_ACCENT = "#8B5E3C"


def _get_db_connection():
    return psycopg2.connect(
        dbname=os.getenv("POSTGRES_DB", "hoja"),
        user=os.getenv("POSTGRES_USER", "postgres"),
        password=required_secret("POSTGRES_PASSWORD"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
    )


def _ensure_draw_state_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hoja_draw_sessions (
                session_key TEXT PRIMARY KEY,
                payload JSONB NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _save_draw_state(session_key: str, payload: dict):
    conn = _get_db_connection()
    try:
        _ensure_draw_state_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO hoja_draw_sessions (session_key, payload, updated_at)
                VALUES (%s, %s::jsonb, NOW())
                ON CONFLICT (session_key) DO UPDATE SET
                    payload = EXCLUDED.payload,
                    updated_at = NOW()
                """,
                (str(session_key), json.dumps(payload or {}, ensure_ascii=False)),
            )
        conn.commit()
    finally:
        conn.close()


def _get_draw_state(session_key: str):
    conn = _get_db_connection()
    try:
        _ensure_draw_state_table(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT payload FROM hoja_draw_sessions WHERE session_key = %s", (str(session_key),))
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


def _delete_draw_state(session_key: str):
    conn = _get_db_connection()
    try:
        _ensure_draw_state_table(conn)
        with conn.cursor() as cur:
            cur.execute("DELETE FROM hoja_draw_sessions WHERE session_key = %s", (str(session_key),))
        conn.commit()
    finally:
        conn.close()


def _is_unknown_value(value):
    text = str(value).strip().lower() if value is not None else ""
    return text in {"", "unknown", "未知", "不知道", "none", "null"}


def parse_tanchigou_draw_command(text: str):
    raw = str(text or "").strip()
    if re.match(r"^/draw(?:\s+(\d+))?\s*$", raw, re.IGNORECASE):
        m = re.match(r"^/draw(?:\s+(\d+))?\s*$", raw, re.IGNORECASE)
        count = int(m.group(1) or "1")
        if count < 1:
            count = 1
        if count > 3:
            count = 3
        return {"action": "draw", "count": count}
    if re.match(r"^貪吃狗[!！]\s*重置抽籤卡池\s*$", raw):
        return {"action": "reset_pool"}
    if re.match(r"^貪吃狗[!！]\s*重抽\s*$", raw):
        return {"action": "reroll"}

    m = re.match(r"^貪吃狗[!！]\s*抽籤(?:\s+(\d+))?\s*$", raw)
    if not m:
        return None

    count = int(m.group(1) or "1")
    if count < 1:
        count = 1
    if count > 3:
        count = 3
    return {"action": "draw", "count": count}


def _fetch_random_shop_candidates(user_id: str, limit: int = 30):
    db = DatabaseManager(str(user_id))
    rows = []
    try:
        db.check_and_create_table()
        with db.conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    SELECT shop_name, address, conclusion, gmap_link, post_url,
                           latitude, longtitude, google_rating, google_review, user_review
                    FROM {}
                    WHERE COALESCE(shop_name, '') <> ''
                      AND COALESCE(address, '') <> ''
                    ORDER BY RANDOM()
                    LIMIT %s
                    """
                ).format(sql.Identifier(str(user_id))),
                (max(1, int(limit)),),
            )
            fetched = cur.fetchall() or []
            for item in fetched:
                name, addr, conclusion, gmap_link, post_url, latitude, longtitude, google_rating, google_review, user_review = item
                if _is_unknown_value(name) or _is_unknown_value(addr):
                    continue
                rows.append(
                    {
                        "shop_name": str(name).strip(),
                        "address": str(addr).strip(),
                        "conclusion": str(conclusion or "").strip(),
                        "gmap_link": str(gmap_link or "").strip(),
                        "post_url": str(post_url or "").strip(),
                        "latitude": str(latitude or "").strip(),
                        "longtitude": str(longtitude or "").strip(),
                        "google_rating": str(google_rating or "").strip(),
                        "google_review": str(google_review or "").strip(),
                        "user_review": str(user_review or "").strip(),
                    }
                )
    finally:
        db.close()
    return rows


def _resolve_draw_table_name(user_id: str, notebook_id: str = "") -> str:
    notebook = str(notebook_id or "").strip() or f"personal:{user_id}"
    conn = _get_db_connection()
    try:
        # Group target IDs are generated internally from verified LINE events.
        group_id = ""
        if str(user_id).startswith("g_C"):
            group_id = str(user_id)[2:]
        row = require_access(conn, user_id, notebook, trusted_group_id=group_id)
        return str(row["source_table_name"])
    finally:
        conn.close()


def _shop_key(item: dict) -> str:
    return "|".join(
        [
            str(item.get("shop_name", "")).strip(),
            str(item.get("address", "")).strip(),
            str(item.get("post_url", "")).strip(),
        ]
    )


def _build_food_journal_url(item: dict, notebook_id: str = "") -> str:
    lat = str(item.get("latitude") or "").strip()
    lng = str(item.get("longtitude") or "").strip()
    if _is_unknown_value(lat) or _is_unknown_value(lng):
        return ""
    url = web_url(f"/u/redirect?lat={lat}&lng={lng}")
    notebook = str(notebook_id or "").strip()
    if notebook:
        url += f"&notebook_id={notebook}"
    return url


def _append_if_known(contents, label: str, value: str):
    text = str(value or "").strip()
    if _is_unknown_value(text):
        return
    contents.append({"type": "text", "text": label, "size": "xs", "color": FLEX_COLOR_SUBTEXT, "margin": "md"})
    contents.append({"type": "text", "text": text, "size": "sm", "wrap": True, "color": FLEX_COLOR_TEXT})


def _build_draw_result_flex(picks, is_reroll: bool = False, note_text: str = "", force_reset_button: bool = False, notebook_id: str = ""):
    main = picks[0]
    backups = picks[1:]

    body_contents = [
        {"type": "text", "text": "🔁 重抽結果" if is_reroll else "🎯 抽籤結果", "weight": "bold", "size": "md", "color": FLEX_COLOR_TEXT},
        {"type": "text", "text": f"餐廳名稱：{main['shop_name']}", "size": "sm", "weight": "bold", "wrap": True, "color": FLEX_COLOR_TEXT},
        {"type": "text", "text": main.get("address", ""), "size": "xs", "color": FLEX_COLOR_SUBTEXT, "wrap": True},
    ]
    _append_if_known(body_contents, "Google星等", main.get("google_rating"))
    _append_if_known(body_contents, "評價", main.get("google_review"))
    _append_if_known(body_contents, "你的評價", main.get("user_review") or main.get("conclusion"))

    if backups:
        body_contents.append(
            {
                "type": "text",
                "text": "備選：" + "、".join([b.get("shop_name", "") for b in backups if b.get("shop_name")]),
                "size": "sm",
                "wrap": True,
                "margin": "md",
            }
        )

    if note_text:
        body_contents.append({"type": "text", "text": note_text, "size": "sm", "wrap": True, "margin": "md", "color": FLEX_COLOR_ACCENT})

    footer_buttons = []
    if main.get("gmap_link") and not _is_unknown_value(main.get("gmap_link")):
        footer_buttons.append(
            {
                "type": "button",
                "style": "primary",
                "color": FLEX_COLOR_PRIMARY,
                "height": "sm",
                "action": {"type": "uri", "label": "直接出發", "uri": main.get("gmap_link")},
            }
        )

    if main.get("post_url") and not _is_unknown_value(main.get("post_url")):
        footer_buttons.append(
            {
                "type": "button",
                "style": "primary",
                "color": FLEX_COLOR_ACCENT,
                "height": "sm",
                "margin": "sm",
                "action": {"type": "uri", "label": "原始PO文", "uri": main.get("post_url")},
            }
        )

    food_journal_url = _build_food_journal_url(main, notebook_id=notebook_id)
    if food_journal_url:
        footer_buttons.append(
            {
                "type": "button",
                "style": "primary",
                "color": FLEX_COLOR_ACCENT,
                "height": "sm",
                "margin": "sm",
                "action": {"type": "uri", "label": "看食記", "uri": food_journal_url},
            }
        )

    if force_reset_button:
        footer_buttons.append(
            {
                "type": "button",
                "style": "primary",
                "color": FLEX_COLOR_PRIMARY,
                "height": "sm",
                "margin": "sm",
                "action": {"type": "message", "label": "重置抽籤卡池", "text": "貪吃狗！重置抽籤卡池"},
            }
        )
    else:
        footer_buttons.append(
            {
                "type": "button",
                "style": "primary",
                "color": FLEX_COLOR_ACCENT,
                "height": "sm",
                "margin": "sm",
                "action": {"type": "message", "label": "重抽一次", "text": "貪吃狗！重抽"},
            }
        )

    return FlexSendMessage(
        alt_text=f"抽籤結果：{main['shop_name']}",
        contents={
            "type": "bubble",
            "styles": {
                "body": {"backgroundColor": FLEX_COLOR_BG},
                "footer": {"backgroundColor": FLEX_COLOR_BG},
            },
            "body": {"type": "box", "layout": "vertical", "contents": body_contents},
            "footer": {"type": "box", "layout": "vertical", "contents": footer_buttons},
        },
    )


def handle_group_draw_command(user_id: str, command: dict, notebook_id: str = ""):
    action = (command or {}).get("action")
    active_notebook_id = str(notebook_id or "").strip()
    session_key = f"draw:{active_notebook_id or str(user_id)}"

    if action == "reset_pool":
        _delete_draw_state(session_key)
        return TextSendMessage("抽籤卡池已重置，現在可重新用「貪吃狗！抽籤」建立新卡池。")

    if action == "reroll":
        state = _get_draw_state(session_key)
        if not state:
            return TextSendMessage("還沒有上一輪抽籤結果，先用「貪吃狗！抽籤」抽一次吧。")
        pool = list(state.get("remaining_pool") or [])
        count = int(state.get("count") or 1)
        notebook_id = str(state.get("notebook_id") or notebook_id or "").strip()
        _resolve_draw_table_name(str(user_id), notebook_id)
    else:
        count = int((command or {}).get("count") or 1)
        draw_table_name = _resolve_draw_table_name(str(user_id), notebook_id=active_notebook_id)
        full_pool = _fetch_random_shop_candidates(draw_table_name, limit=30)
        if not full_pool:
            return TextSendMessage("目前候選店家不足，先貼幾篇食記給我再抽喔。")
        pool = list(full_pool)

    if not pool:
        return TextSendMessage("你的食記裡沒那麼多餐廳啦！請按「重置抽籤卡池」後再抽。")

    pick_count = min(count, len(pool))
    picks = random.sample(pool, pick_count)
    picked_keys = {_shop_key(item) for item in picks}
    remaining_pool = [item for item in pool if _shop_key(item) not in picked_keys]
    _save_draw_state(session_key, {"remaining_pool": remaining_pool, "count": count, "notebook_id": str(notebook_id or "").strip()})

    if len(pool) < count:
        return _build_draw_result_flex(
            picks,
            is_reroll=(action == "reroll"),
            note_text="你的食記裡沒那麼多餐廳啦！",
            force_reset_button=True,
            notebook_id=str(notebook_id or "").strip(),
        )

    return _build_draw_result_flex(picks, is_reroll=(action == "reroll"), notebook_id=str(notebook_id or "").strip())
