import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from linebot.models import FlexSendMessage, TextSendMessage

import linet


def _restaurant_data(ai_summary=True, same_name=False):
    data = {
        "店家名稱": "慧茗美食坊",
        "Google店家名稱": "慧茗美食坊" if same_name else "慧茗精緻美食",
        "店家地址": "高雄市苓雅區三多二路61號",
        "評語": "月底有買一送一活動，排骨外酥內嫩。",
        "推薦餐點": "香辣蛙、蒜香牛排",
        "Google星等": "4.9",
        "google_rating_count": 377,
        "ai_labels": ["🔥 買一送一", "👥 聚餐很適合"],
    }
    if ai_summary:
        data["google_gemini_summary"] = "顧客喜歡排骨與滷肉飯。部分評論提到服務偶爾不穩定。"
    return data


def _collect_texts(node):
    if isinstance(node, dict):
        values = []
        if node.get("type") == "text":
            values.append(node.get("text", ""))
        for value in node.values():
            values.extend(_collect_texts(value))
        return values
    if isinstance(node, list):
        values = []
        for value in node:
            values.extend(_collect_texts(value))
        return values
    return []


def _collect_buttons(node):
    if isinstance(node, dict):
        values = [node] if node.get("type") == "button" else []
        for value in node.values():
            values.extend(_collect_buttons(value))
        return values
    if isinstance(node, list):
        values = []
        for value in node:
            values.extend(_collect_buttons(value))
        return values
    return []


def test_google_rating_line_matches_compact_google_style():
    assert linet._format_google_rating_line("4.9", 377) == "4.9 ⭐⭐⭐⭐⭐ (377)"
    assert linet._format_google_rating_line("4.4", None) == "4.4 ⭐⭐⭐⭐"


def test_copyable_text_formats_names_sections_dishes_and_labels():
    text = linet._build_restaurant_copy_text(_restaurant_data())

    assert text.startswith("🍽️ 慧茗美食坊（慧茗精緻美食）\n📍 高雄市苓雅區三多二路61號")
    assert "4.9 ⭐⭐⭐⭐⭐ (377)" in text
    assert "📝 貼文總結\n月底有買一送一活動，排骨外酥內嫩。" in text
    assert "👑 推薦餐點\n- 🌶️ 香辣蛙｜🥩 蒜香牛排" in text
    assert "🤖 AI 總結\n- 顧客喜歡排骨與滷肉飯。\n- 部分評論提到服務偶爾不穩定。" in text
    assert text.endswith("- 顧客喜歡排骨與滷肉飯。\n- 部分評論提到服務偶爾不穩定。")
    assert "🔥 買一送一" not in text
    assert "【" not in text
    assert "標籤" not in text


def test_copyable_text_omits_duplicate_google_name_and_missing_gemini_section():
    text = linet._build_restaurant_copy_text(_restaurant_data(ai_summary=False, same_name=True))

    assert text.splitlines()[0] == "🍽️ 慧茗美食坊"
    assert "慧茗美食坊（慧茗美食坊）" not in text
    assert "🤖 AI 總結" not in text


def test_ai_labels_are_deduplicated_limited_and_have_fallback():
    labels = linet._normalize_ai_labels(
        [
            "😋 好吃",
            "😋 好吃",
            "💰 平價",
            "🔥 人氣店",
            "👥 聚餐",
            "🚇 捷運近",
            "✨ 乾淨",
        ]
    )

    assert labels == ["😋 好吃", "💰 平價", "🔥 人氣店", "👥 聚餐", "🚇 捷運近"]
    assert linet._normalize_ai_labels([]) == ["這家店，無法被貪吃狗定義"]


def test_success_message_is_copyable_text_followed_by_button_only_flex():
    messages = linet._build_restaurant_success_message(
        {
            "restaurant_data": _restaurant_data(),
            "gmap_link": "https://maps.example.com/store",
            "reservation_info": "電話: 077115161；官網: https://example.com/store",
        },
        food_journal_url="https://twtools.xyz/u/detail",
    )

    assert isinstance(messages, list)
    assert len(messages) == 2
    assert isinstance(messages[0], TextSendMessage)
    assert isinstance(messages[1], FlexSendMessage)
    assert _collect_texts(messages[1].contents.as_json_dict()) == [
        "🔥 買一送一",
        "👥 聚餐很適合",
    ]
    labels = [
        button["action"]["label"]
        for button in _collect_buttons(messages[1].contents.as_json_dict())
    ]
    # 食記排第一，文案帶當前食記名；沒有名稱時退回「在食記中瀏覽」
    assert labels == ["在食記中瀏覽", "在 Google 地圖打開", "一鍵撥號", "打開官網", "Hoja AI訂位助理 (搶先體驗)", "💚 分享給好友"]


def test_pill_rows_pack_by_width_and_cycle_colors():
    box = linet._build_label_pill_box(["😋 好吃", "💰 平價", "🔥 人氣店", "👥 聚餐", "🚇 捷運近"])

    rows = box["contents"]
    assert [len(row["contents"]) for row in rows] == [3, 2]
    first_pill = rows[0]["contents"][0]
    assert first_pill["flex"] == 0
    assert first_pill["cornerRadius"] == "20px"
    assert first_pill["backgroundColor"] == linet.FLEX_LABEL_PILL_COLORS[0]
    assert rows[1]["contents"][0]["backgroundColor"] == linet.FLEX_LABEL_PILL_COLORS[3]
    assert linet._build_label_pill_box([]) is None


def test_labels_alone_still_produce_a_flex_bubble():
    flex = linet._build_google_map_flex("Unknown", "測試餐廳", labels=["🔥 人氣店"])

    assert _collect_buttons(flex.contents.as_json_dict()) == []
    assert _collect_texts(flex.contents.as_json_dict()) == ["🔥 人氣店"]


def test_unknown_map_and_contact_values_leave_only_label_pills():
    messages = linet._build_restaurant_success_message(
        {
            "restaurant_data": _restaurant_data(),
            "gmap_link": "Unknown",
            "reservation_info": "不知道",
        },
        food_journal_url="Unknown",
    )

    assert len(messages) == 2
    assert isinstance(messages[0], TextSendMessage)
    assert _collect_buttons(messages[1].contents.as_json_dict()) == []
    assert _collect_texts(messages[1].contents.as_json_dict()) == [
        "🔥 買一送一",
        "👥 聚餐很適合",
    ]


def test_invalid_website_is_omitted_but_valid_map_survives():
    flex = linet._build_google_map_flex(
        "https://maps.example/store",
        "測試餐廳",
        website="javascript:alert(1)",
    )
    buttons = _collect_buttons(flex.contents.as_json_dict())
    assert buttons[0]["action"]["uri"] == "https://maps.example/store"
    assert buttons[2]["action"]["label"] == "💚 分享給好友"
    assert len(buttons) == 3


def _flex_button_labels(payloads):
    for message in payloads:
        if not isinstance(message, FlexSendMessage):
            continue
        return [
            button["action"]["label"]
            for button in _collect_buttons(message.contents.as_json_dict())
        ]
    return []


def _reply_with_journal():
    return {
        "restaurant_data": {
            "店家名稱": "亞盧義大利窯烤",
            "店家地址": "台北市大安區基隆路二段270號2樓",
            "評語": "窯烤披薩好吃",
            "ai_labels": ["🍕 窯烤披薩"],
        },
        "gmap_link": "https://maps.google.com/?q=1",
        "reservation_info": "電話: 02-27521234",
    }


def test_journal_button_is_first_and_named_after_the_notebook(monkeypatch):
    monkeypatch.setattr(linet.HugginManager, "generate_restaurant_labels", lambda *a, **k: [])
    payloads = linet._build_restaurant_success_message(
        _reply_with_journal(),
        food_journal_url="https://twtools.xyz/u/U1/restaurants/abc",
        notebook_name="小資吃貨團",
    )
    labels = _flex_button_labels(payloads)
    assert labels[0] == "在小資吃貨團中瀏覽"
    assert "在 Google 地圖打開" in labels
    assert labels.index("在小資吃貨團中瀏覽") < labels.index("在 Google 地圖打開")


def test_journal_button_falls_back_without_a_notebook_name(monkeypatch):
    monkeypatch.setattr(linet.HugginManager, "generate_restaurant_labels", lambda *a, **k: [])
    payloads = linet._build_restaurant_success_message(
        _reply_with_journal(),
        food_journal_url="https://twtools.xyz/u/U1/restaurants/abc",
    )
    assert _flex_button_labels(payloads)[0] == "在食記中瀏覽"


def test_map_stays_first_when_there_is_no_journal_link(monkeypatch):
    monkeypatch.setattr(linet.HugginManager, "generate_restaurant_labels", lambda *a, **k: [])
    payloads = linet._build_restaurant_success_message(_reply_with_journal(), notebook_name="小資吃貨團")
    labels = _flex_button_labels(payloads)
    assert labels[0] == "在 Google 地圖打開"
    assert not any("瀏覽" in label for label in labels)


def test_long_notebook_names_stay_within_the_line_label_limit():
    # LINE 的 uri action label 上限 20 字，食記名是使用者自訂的
    label = linet._journal_button_label("台南美食一日五餐吃到撐爆的行程筆記本")
    assert len(label) <= linet.FLEX_BUTTON_LABEL_MAX
    assert label.startswith("在") and label.endswith("中瀏覽") and "…" in label
    assert linet._journal_button_label("我的食記") == "在我的食記中瀏覽"
    assert linet._journal_button_label("   ") == "在食記中瀏覽"
