"""Public place fields only. Never serialize the source bubble or notebook state."""
import hashlib
import json
import logging
import os
import sqlite3
from contextlib import closing
from pathlib import Path
import re
from urllib.parse import quote, urlencode, urlsplit

from itsdangerous import URLSafeSerializer

from google_maps_domains import GOOGLE_DOMAINS
from web_links import web_url


def serializer():
    return URLSafeSerializer(os.environ["FLASK_SECRET_KEY"], salt="foodiedog-place-share-v1")


def _field(value, limit):
    text = " ".join(str(value or "").split())
    return "" if text.lower() in {"未知", "不知道", "unknown", "none", "null"} else text[:limit]


def _map_link(raw):
    try:
        url = urlsplit(raw)
        host = url.hostname or ""
    except ValueError:
        return ""
    if url.scheme != "https" or host != url.netloc or len(raw) > 280:
        return ""
    if host == "maps.app.goo.gl" or (host == "goo.gl" and url.path.startswith("/maps/")):
        return raw
    if host.startswith("maps.") and host[5:] in GOOGLE_DOMAINS:
        return raw
    if host.removeprefix("www.") in GOOGLE_DOMAINS and url.path.startswith("/maps"):
        return raw
    return ""


def native_share(place):
    text = "\n".join(filter(None, ["🐶 貪吃狗推薦｜" + place["name"], place["address"], place["map"]]))
    uri = "https://line.me/R/share?text=" + quote(text, safe="")
    if len(uri) > 1000:
        uri = "https://line.me/R/share?text=" + quote(place["name"] + "\n" + place["map"], safe="")
    return uri if len(uri) <= 1000 else "https://line.me/R/share?text=" + quote(place["map"], safe="")


def _store():
    directory = Path(os.getenv("FOODIEDOG_SHARE_DIR") or Path.home() / ".local/share/foodiedog")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "cards.sqlite3", timeout=2)
    db.execute("CREATE TABLE IF NOT EXISTS cards (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
    return db


def save_card(place, card):
    # Only the public view is stored. Identical cards reuse a single immutable copy.
    payload = json.dumps({**place, "card": card}, ensure_ascii=False, sort_keys=True)
    key = hashlib.sha256(payload.encode()).hexdigest()[:32]
    with closing(_store()) as db, db:
        db.execute("INSERT OR IGNORE INTO cards VALUES (?, ?)", (key, payload))
    return key


def load_card(key):
    if not re.fullmatch("[a-f0-9]{32}", key):
        return None
    with closing(_store()) as db:
        row = db.execute("SELECT payload FROM cards WHERE id=?", (key,)).fetchone()
    return dict(json.loads(row[0]), key=key) if row else None


def resolve_token(token):
    data = serializer().loads(token)
    # Older links contain only the public name, address, map and rating.
    return load_card(data["key"]) if "key" in data else data


def _share_uri(payload):
    return f"https://liff.line.me/{os.environ['FOODIEDOG_SHARE_LIFF_ID']}?p={serializer().dumps(payload)}"


def share_action(name, row, map_uri, card=None):
    name = _field(name, 48)
    if not name:
        return None
    address = _field(row.get("店家地址"), 80)
    link = _map_link(map_uri or "")
    if not link:
        query = {"api": "1", "query": (name + " " + address).strip()}
        pid = str(row.get("google_place_id") or "")
        if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", pid):
            query["query_place_id"] = pid
        prefix = "https://www.google.com/maps/search/?"
        link = prefix + urlencode(query)
        if len(quote(link, safe="")) > 880:
            query["query"] = name
            link = prefix + urlencode(query)
    place = dict(name=name, address=address, map=link, rating=_field(row.get("Google星等"), 8))
    uri = native_share(place)
    liff_id = os.getenv("FOODIEDOG_SHARE_LIFF_ID")
    if liff_id and os.getenv("FOODIEDOG_SHARE_PICKER_ENABLED") == "1":
        payload = place
        if card:
            try:
                payload = {"key": save_card(place, card)}
            except (OSError, sqlite3.Error):
                logging.exception("Could not persist public place card")
        candidate = _share_uri(payload)
        if len(candidate) <= 1000:
            uri = candidate
    return {"type": "uri", "label": "💚 分享給好友", "uri": uri}


def chat_uri(text):
    account = os.getenv("FOODIEDOG_LINE_BASIC_ID", "@869zmlfs")
    return "https://line.me/R/oaMessage/" + quote(account, safe="") + "/?" + quote(text, safe="")


def shared_message(place):
    from copy import deepcopy
    if "card" in place:
        bubble = deepcopy(place["card"])
        buttons = bubble["footer"]["contents"]
        buttons.insert(0, flex_button({"type": "uri", "label": "🦴 收藏到［我的食記］",
                                       "uri": chat_uri(place["map"])}, "#E28B2E"))
        buttons.append(flex_button({"type": "uri", "label": "💚 分享給好友",
                                    "uri": _share_uri({"key": place["key"]})}, "#E3F5E9", "#23754B"))
        buttons.append(flex_button({"type": "uri", "label": "🚩 回報錯誤",
                                    "uri": chat_uri("回報地點 " + place["key"])}, "#FFF1EE", "#A65655"))
    else:
        body = [{"type": "text", "text": place["name"], "weight": "bold", "size": "lg", "wrap": True}]
        for text in (("⭐ " + place["rating"]) if place["rating"] else "", place["address"]):
            if text:
                body.append({"type": "text", "text": text, "size": "sm", "wrap": True})
        buttons = [flex_button({"type": "uri", "label": "🦴 收藏到［我的食記］",
                                "uri": chat_uri(place["map"])}, "#E28B2E"),
                   flex_button({"type": "uri", "label": "➤ 開始導航", "uri": place["map"]}, "#E6F1F8", "#366C87"),
                   booking_preview_button()]
        if os.getenv("FOODIEDOG_SHARE_LIFF_ID"):
            buttons.append(flex_button({"type": "uri", "label": "💚 分享給好友",
                                        "uri": _share_uri(place)}, "#E3F5E9", "#23754B"))
        bubble = {"type": "bubble", "body": {"type": "box", "layout": "vertical", "spacing": "sm",
                  "backgroundColor": "#FFF7EC", "contents": body},
                  "footer": {"type": "box", "layout": "vertical", "spacing": "sm",
                             "backgroundColor": "#FFF7EC", "contents": buttons}}
    return {"type": "flex", "altText": "貪吃狗｜" + place["name"], "contents": bubble}


def flex_button(action, color, text_color=None):
    if text_color:
        return {
            "type": "box", "layout": "vertical", "backgroundColor": color,
            "cornerRadius": "8px", "paddingAll": "9px",
            "contents": [{"type": "text", "text": action["label"], "color": text_color,
                          "size": "sm", "weight": "bold", "align": "center", "wrap": True}],
            "action": action,
        }
    return {"type": "button", "style": "primary", "color": color, "height": "sm", "action": action}


def booking_preview_button():
    return flex_button(
        {
            "type": "uri",
            "label": "Hoja AI訂位助理 (搶先體驗)",
            "uri": web_url("/u/booking-preview"),
        },
        "#31845A",
    )
