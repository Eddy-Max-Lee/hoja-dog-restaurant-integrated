#!/usr/bin/env python3
import sys

sys.path.append("/code/hoja_dog_integrated/bot/src")

import linet
import myHuggin
import tanchigou_draw
import psycopg2
import sys as _sys
_sys.path.append("/code/hoja_dog_integrated/web")
import main as web_main


def main():
    assert linet._parse_hoja_command("Hoja啟動")["action"] == linet.HOJA_ACTION_ACTIVATE
    assert linet._parse_hoja_command("hoja起床")["action"] == linet.HOJA_ACTION_ACTIVATE
    assert linet._parse_hoja_command("/啟動")["action"] == linet.HOJA_ACTION_ACTIVATE
    assert linet._parse_hoja_command("/s")["action"] == linet.HOJA_ACTION_ACTIVATE
    assert linet._parse_hoja_command("貪吃狗啟動")["action"] == linet.HOJA_ACTION_ACTIVATE

    assert linet._parse_hoja_command("Hoja閉嘴")["action"] == linet.HOJA_ACTION_MUTE
    assert linet._parse_hoja_command("/安靜")["action"] == linet.HOJA_ACTION_MUTE
    assert linet._parse_hoja_command("/q")["action"] == linet.HOJA_ACTION_MUTE
    assert linet._parse_hoja_command("貪吃狗！新食記")["action"] == linet.HOJA_ACTION_NEW_NOTEBOOK
    assert linet._parse_hoja_command("/create")["action"] == linet.HOJA_ACTION_NEW_NOTEBOOK
    assert linet._parse_hoja_command("Hoja！當前食記")["action"] == linet.HOJA_ACTION_SHOW_CURRENT
    assert linet._parse_hoja_command("貪吃狗!打開食記")["action"] == linet.HOJA_ACTION_OPEN_CURRENT
    assert linet._parse_hoja_command("/打開當前食記")["action"] == linet.HOJA_ACTION_OPEN_CURRENT
    assert linet._parse_hoja_command("/open")["action"] == linet.HOJA_ACTION_OPEN_CURRENT
    assert linet._parse_hoja_command("/變更當前食記")["action"] == linet.HOJA_ACTION_CHANGE_CURRENT
    assert linet._parse_hoja_command("/change")["action"] == linet.HOJA_ACTION_CHANGE_CURRENT
    assert linet._parse_hoja_command("HOJA！投票")["action"] == linet.HOJA_ACTION_CREATE_VOTE
    assert linet._parse_hoja_command("Hoja！怎麼用？")["action"] == linet.HOJA_ACTION_SHOW_HELP
    assert linet._parse_hoja_command("貪吃狗!怎麼用？")["action"] == linet.HOJA_ACTION_SHOW_HELP
    assert linet._parse_hoja_command("貪吃狗怎麼用？")["action"] == linet.HOJA_ACTION_SHOW_HELP
    assert linet._parse_hoja_command("hoja?")["action"] == linet.HOJA_ACTION_SHOW_HELP
    assert linet._parse_hoja_command("/？")["action"] == linet.HOJA_ACTION_SHOW_HELP
    assert linet._parse_hoja_command("Hoja!新食記")["action"] == linet.HOJA_ACTION_NEW_NOTEBOOK
    assert linet._parse_hoja_command("/陪我玩")["action"] == linet.HOJA_ACTION_SHOW_HELP
    assert linet._parse_hoja_command("/?")["action"] == linet.HOJA_ACTION_SHOW_HELP
    assert linet._parse_semantic_hoja_command("打開我的食記", source_type="user")["action"] == linet.HOJA_ACTION_OPEN_CURRENT
    assert linet._parse_semantic_hoja_command("怎麼操作", source_type="user")["action"] == linet.HOJA_ACTION_SHOW_HELP
    assert linet._parse_semantic_hoja_command("換食記", source_type="group") is None
    assert linet._parse_semantic_hoja_command("怎麼操作", source_type="group") is None
    assert linet._parse_semantic_hoja_command("打開我的食記", source_type="group") is None
    assert linet._parse_semantic_hoja_command("新在靈有使用說明書吧", source_type="group") is None

    assert linet._parse_hoja_command("一起玩") is None
    assert linet._parse_hoja_command("安靜") is None
    assert linet._parse_hoja_command("閉嘴") is None
    assert linet._parse_hoja_command("新食記") is None
    assert linet._parse_hoja_command("貪吃狗/?") is None
    assert linet._parse_hoja_command("Hoja閉嘴先") is None
    assert linet._parse_hoja_command("hoja啟動一下") is None
    assert linet._parse_hoja_command("我覺得Hoja啟動很酷") is None

    assert linet._is_group_command_open("Hoja啟動")
    assert linet._is_group_command_open("/起床")
    assert not linet._is_group_command_open(" Hoja啟動")

    assert linet._is_group_command_close("Hoja閉嘴")
    assert linet._is_group_command_close("/安靜")
    assert not linet._is_group_command_close("\tHoja閉嘴")

    assert linet._extract_first_url("abc https://example.com/1") == "https://example.com/1"
    assert linet._extract_first_url("www.example.com only") == ""
    assert linet._extract_first_url("http://example.com") == "http://example.com"

    assert linet._parse_tanchigou_draw_command("貪吃狗！抽籤") == {"action": "draw", "count": 1}
    assert linet._parse_tanchigou_draw_command("/draw") == {"action": "draw", "count": 1}
    assert linet._parse_tanchigou_draw_command("/draw 3") == {"action": "draw", "count": 3}
    assert linet._parse_tanchigou_draw_command("貪吃狗！抽籤 3") == {"action": "draw", "count": 3}
    assert linet._parse_tanchigou_draw_command("貪吃狗！抽籤 99") == {"action": "draw", "count": 3}
    assert linet._parse_tanchigou_draw_command("貪吃狗！重抽") == {"action": "reroll"}
    assert linet._parse_tanchigou_draw_command("貪吃狗！重置抽籤卡池") == {"action": "reset_pool"}
    assert linet._parse_tanchigou_draw_command("貪吃狗抽籤") is None
    assert linet._parse_tanchigou_draw_command("/draw")["action"] == "draw"

    assert linet._is_recommendation_query("蘆洲晚餐推薦")
    assert linet._is_recommendation_query("明天有什麼吃的？")
    assert linet._is_recommendation_query("嘉義可以吃甚麼？")
    assert linet._is_recommendation_query("吃啥？")
    assert not linet._is_recommendation_query("今天把文件補完")
    assert linet._is_usage_query("怎麼用？")

    assert linet._looks_restaurant_related_text("台北市大安區和平東路三段100號，這家拉麵超好吃", user_id="u")
    assert linet._looks_restaurant_related_text("這間早午餐很讚，想去二訪", user_id="u")
    assert linet._looks_restaurant_related_text("小串堂", user_id="u")
    assert linet._looks_restaurant_related_text("湘鼎坊", user_id="u")
    assert not linet._looks_restaurant_related_text("今天開會改需求，晚上再說", user_id="u")

    # avoid LLM call in unit tests for very short noise
    linet.NAME_LIKE_CACHE["ok"] = False
    assert not linet._looks_restaurant_related_text("ok", user_id="u")

    # fallback path should still classify short shop-like names
    assert linet._looks_restaurant_related_text("好味食堂", user_id="u")

    flex = linet._build_pending_text_confirm_flex("sid123", {"店家名稱": "測試店", "店家地址": "台北市中正區測試路1號"})
    assert getattr(flex, "alt_text", "") == "偵測到可能是餐廳資訊，是否寫入？"

    help_flex = linet._build_hoja_help_flex()
    assert getattr(help_flex, "alt_text", "") == "Hoja 使用說明"
    help_contents = help_flex.contents.as_json_dict()
    assert help_contents["type"] == "carousel"
    assert len(help_contents["contents"]) == 2
    assert help_contents["contents"][0]["body"]["contents"][0]["text"] == "Hoja指令列表(1/2)"
    assert help_contents["contents"][1]["body"]["contents"][0]["text"] == "Hoja指令列表(2/2)"
    assert help_contents["contents"][0]["body"]["contents"][2]["action"]["text"] == "貪吃狗！怎麼用？"
    assert help_contents["contents"][0]["body"]["contents"][3]["action"]["text"] == "/?"
    assert help_contents["contents"][1]["body"]["contents"][2]["action"]["text"] == "貪吃狗!變更食記"
    assert help_contents["contents"][1]["body"]["contents"][-3]["text"] == "備註"
    assert "打短的比較方便" in help_contents["contents"][1]["body"]["contents"][-2]["text"]
    assert "複數個LineBot" in help_contents["contents"][1]["body"]["contents"][-1]["text"]

    group_help_flex = linet._build_hoja_help_flex(source_type="group")
    group_help_contents = group_help_flex.contents.as_json_dict()
    assert len(group_help_contents["contents"]) == 3
    assert group_help_contents["contents"][2]["body"]["contents"][2]["action"]["text"] == "貪吃狗啟動"
    assert group_help_contents["contents"][2]["body"]["contents"][3]["action"]["text"] == "/s"

    open_flexes = linet._build_open_current_notebook_flexes("東京拉麵散步", "personal:u:abc123")
    assert len(open_flexes) == 2
    assert getattr(open_flexes[0], "alt_text", "") == "當前食記"
    open_flex_1 = open_flexes[0].contents.as_json_dict()
    open_flex_2 = open_flexes[1].contents.as_json_dict()
    assert open_flex_1["body"]["contents"][1]["text"] == "打開「東京拉麵散步」"
    assert open_flex_1["body"]["contents"][2]["action"]["label"] == "打開東京拉麵散步"
    assert open_flex_1["body"]["contents"][2]["action"]["uri"] == "https://twtools.xyz/u/direct?notebook_id=personal%3Au%3Aabc123"
    assert getattr(open_flexes[1], "alt_text", "") == "發送座標來打開個人食記"
    assert open_flex_2["hero"]["url"] == "https://twtools.xyz/u/help-images/1-intro-location.png"
    assert "位置資訊" in open_flex_2["body"]["contents"][1]["text"]

    # Membership changes must use a reason-aware, verified grant path. Real SQL
    # regressions live in Web's tests/test_notebook_access_security.py.
    assert not hasattr(linet, "_add_notebook_member")

    original_huggin = linet.HugginManager
    original_geo = linet.GeoManager
    original_merge = linet._merge_conclusion_with_google
    original_db = linet.handle_database_operations
    original_thread = linet.threading.Thread
    try:
        class StubHuggin:
            def extract_restaurant_candidates(self, text, line_user_id=None):
                return [{"name": "基隆美食魚丸伯仔", "address": "基隆市仁愛區愛三路56號", "dishes": "魚丸伯仔"}]

        class StubGeo:
            def enrich_restaurant_with_google(self, shop_name="", address="", strategy=None):
                return {
                    "shop_name": "基隆魚丸伯仔",
                    "google_address": "基隆市仁愛區愛三路56號",
                    "rating": "4.3",
                    "reservation_info": "電話: 02-2424-8831",
                    "latitude": "25.128",
                    "longitude": "121.741",
                    "gmap_link": "https://maps.example.com/fishball",
                }

        class ImmediateThread:
            def __init__(self, target=None, args=(), kwargs=None):
                self.target = target
                self.args = args
                self.kwargs = kwargs or {}

            def start(self):
                if self.target:
                    self.target(*self.args, **self.kwargs)

        linet.HugginManager = StubHuggin
        linet.GeoManager = StubGeo
        linet._merge_conclusion_with_google = lambda row, meta: None
        linet.handle_database_operations = lambda user_id, row: None
        linet.threading.Thread = ImmediateThread

        intro_reply = linet._try_handle_non_url_restaurant_text(
            "基隆美食魚丸伯仔已經開業六十多年，地址：基隆市仁愛區愛三路56號，電話：02-2424-8831",
            "u",
            "group",
        )
        assert isinstance(intro_reply, list)
        assert "已解析並寫入食記" in intro_reply[0].text
        assert "基隆魚丸伯仔" in intro_reply[0].text
        assert getattr(intro_reply[1], "alt_text", "") == "店家地圖與預約資訊"
    finally:
        linet.HugginManager = original_huggin
        linet.GeoManager = original_geo
        linet._merge_conclusion_with_google = original_merge
        linet.handle_database_operations = original_db
        linet.threading.Thread = original_thread

    def should_group_ignore_plain_text(msg):
        if linet._looks_like_hoja_command_candidate(msg) and linet._parse_hoja_command(msg):
            return False
        if linet._parse_tanchigou_draw_command(msg):
            return False
        return not linet._extract_first_url(msg)

    assert should_group_ignore_plain_text("嘉義可以吃甚麼？")
    assert should_group_ignore_plain_text("基隆美食魚丸伯仔")
    assert not should_group_ignore_plain_text("/draw")
    assert not should_group_ignore_plain_text("貪吃狗！怎麼用？")
    assert not should_group_ignore_plain_text("https://instagram.com/p/test")

    mute_reply = linet._handle_hoja_command({"action": linet.HOJA_ACTION_MUTE}, source_type="group", user_id="u", group_id="g")
    assert '/s" 來重新讓Hoja幫你記錄美食~' in mute_reply.text

    logged_events = []
    original_log_event = linet._log_hoja_event
    try:
        linet._log_hoja_event = lambda **kwargs: logged_events.append(kwargs)
        silent_reply = linet._handle_social_post(
            "https://example.com/post",
            "u",
            lambda _: ("author", ""),
            "網站文章",
            log_context={"chat_type": "group", "chat_group_id": "C123", "chat_name": "測試群"},
        )
        assert silent_reply["silent_group"] is True
        assert any(event.get("event_type") == "group_parse_failed_pre_google" for event in logged_events)
    finally:
        linet._log_hoja_event = original_log_event

    original_huggin = linet.HugginManager
    try:
        class NonFoodGateHuggin:
            def classify_food_content(self, text_to_check, platform_name="", line_user_id=""):
                return {
                    "is_food_related": False,
                    "reason": "這是一個弱電施工服務頁",
                    "confidence": 0.99,
                }

            def extract_restaurant_candidates(self, text, line_user_id=None):
                raise AssertionError("restaurant candidate extraction should not run for non-food content")

            def getGemmniReply(self, text_to_check, line_user_id=""):
                raise AssertionError("summary generation should not run for non-food content")

        linet.HugginManager = NonFoodGateHuggin
        blocked_reply = linet._handle_social_post(
            "https://www.pro360.com.tw/service/267151/ethernet_wiring",
            "u",
            lambda _: ("author", "弱電施工、拉網路線、監視器安裝、客戶好評"),
            "網站文章",
        )
        assert "這篇貼文跟美食無關" in blocked_reply["text"]
    finally:
        linet.HugginManager = original_huggin

    original_huggin = linet.HugginManager
    original_geo = linet.GeoManager
    original_merge = linet._merge_conclusion_with_google
    original_db = linet.handle_database_operations
    original_thread = linet.threading.Thread
    try:
        class HighTierHuggin:
            def is_high_tier_enabled(self, line_user_id):
                return True

            def analyze_food_dialogue(self, text_to_check, max_count=8, line_user_id=""):
                return {
                    "intent": "restaurant_intro",
                    "is_food_related": True,
                    "name_like": True,
                    "reply": "汪，我有抓到這家店，先幫你整理成食記囉！",
                    "restaurants": [
                        {"name": "高階貪吃小館", "address": "台北市大安區高階路1號", "comment": "文章整理", "dishes": "招牌套餐"}
                    ],
                }

        class StubGeo2:
            def enrich_restaurant_with_google(self, shop_name="", address="", strategy=None):
                return {
                    "shop_name": shop_name,
                    "google_address": address,
                    "rating": "4.6",
                    "reservation_info": "電話: 02-1234-5678",
                    "latitude": "25.033",
                    "longitude": "121.543",
                    "gmap_link": "https://maps.example.com/high",
                    "good_review": "氣氛很棒",
                    "bad_review": "熱門時段稍久",
                }

        class ImmediateThread2:
            def __init__(self, target=None, args=(), kwargs=None):
                self.target = target
                self.args = args
                self.kwargs = kwargs or {}

            def start(self):
                if self.target:
                    self.target(*self.args, **self.kwargs)

        linet.HugginManager = HighTierHuggin
        linet.GeoManager = StubGeo2
        linet._merge_conclusion_with_google = lambda row, meta: row.update({"Google評價": "好評：氣氛很棒；負評：熱門時段稍久", "你的評價": row.get("評語", "")})
        linet.handle_database_operations = lambda user_id, row: None
        linet.threading.Thread = ImmediateThread2

        high_tier_reply = linet._try_handle_non_url_restaurant_text(
            "高階貪吃小館超好吃",
            "u",
            "user",
            actor_line_user_id="U00000000000000000000000000000001",
        )
        assert isinstance(high_tier_reply, list)
        assert "汪，我有抓到這家店" in high_tier_reply[0].text
        assert "高階貪吃小館" in high_tier_reply[0].text
    finally:
        linet.HugginManager = original_huggin
        linet.GeoManager = original_geo
        linet._merge_conclusion_with_google = original_merge
        linet.handle_database_operations = original_db
        linet.threading.Thread = original_thread

    original_huggin = linet.HugginManager
    original_recommend = linet._build_recommendation_reply
    try:
        class HighTierChatHuggin:
            def is_high_tier_enabled(self, line_user_id):
                return True

            def analyze_food_dialogue(self, text_to_check, max_count=8, line_user_id=""):
                if "好吃" in text_to_check:
                    return {
                        "intent": "recommendation",
                        "is_food_related": True,
                        "name_like": False,
                        "reply": "汪，我先幫你想附近有什麼可以吃！",
                        "search_keywords": ["台北", "拉麵"],
                        "restaurants": [],
                    }
                return {
                    "intent": "chat",
                    "is_food_related": False,
                    "name_like": False,
                    "reply": "汪，我比較擅長記吃的，你可以貼店名、介紹、網址或位置資訊給我！",
                    "search_keywords": [],
                    "restaurants": [],
                }

        linet.HugginManager = HighTierChatHuggin
        linet._build_recommendation_reply = lambda msg, user_id, **kwargs: linet.TextSendMessage(f"推薦卡:{msg}")

        recommendation_reply = linet._try_handle_non_url_restaurant_text(
            "台北有甚麼好吃的？",
            "u",
            "user",
            actor_line_user_id="U00000000000000000000000000000001",
        )
        assert isinstance(recommendation_reply, list)
        assert recommendation_reply[0].text == "汪，我先幫你想附近有什麼可以吃！"
        assert recommendation_reply[1].text == "推薦卡:台北有甚麼好吃的？"

        chat_reply = linet._try_handle_non_url_restaurant_text(
            "你好呀",
            "u",
            "user",
            actor_line_user_id="U00000000000000000000000000000001",
        )
        assert isinstance(chat_reply, linet.TextSendMessage)
        assert "貼店名、介紹、網址或位置資訊" in chat_reply.text
    finally:
        linet.HugginManager = original_huggin
        linet._build_recommendation_reply = original_recommend

    original_huggin = linet.HugginManager
    try:
        class SemanticCommandHuggin:
            def classify_command_intent(self, text_to_check, candidate_actions, line_user_id=""):
                return {"action": linet.HOJA_ACTION_CHANGE_CURRENT, "confidence": 0.95}

        linet.HugginManager = SemanticCommandHuggin
        semantic_change = linet._parse_semantic_hoja_command(
            "我想切換到別本食記",
            source_type="user",
            actor_line_user_id="U00000000000000000000000000000001",
        )
        assert semantic_change["action"] == linet.HOJA_ACTION_CHANGE_CURRENT
    finally:
        linet.HugginManager = original_huggin

    original_huggin = linet.HugginManager
    try:
        class EmptyHighTierHuggin:
            def is_high_tier_enabled(self, line_user_id):
                return True

            def analyze_food_dialogue(self, text_to_check, max_count=8, line_user_id=""):
                return {
                    "intent": "unknown",
                    "is_food_related": False,
                    "name_like": False,
                    "reply": "",
                    "search_keywords": [],
                    "restaurants": [],
                }

        linet.HugginManager = EmptyHighTierHuggin
        usage_reply = linet._try_handle_non_url_restaurant_text(
            "怎麼用？",
            "u",
            "user",
            actor_line_user_id="U00000000000000000000000000000001",
        )
        assert isinstance(usage_reply, list)
        assert "怎麼用" in usage_reply[0].text
        assert getattr(usage_reply[1], "alt_text", "") == "Hoja 使用說明"
    finally:
        linet.HugginManager = original_huggin

    original_search_current = linet._search_current_notebook_restaurants
    original_google_recommend = linet._query_google_recommendations
    original_get_reco = linet._get_recommendation_session
    original_save_reco = linet._save_recommendation_session
    try:
        saved_reco = {}
        linet._get_recommendation_session = lambda owner_key: saved_reco.get(owner_key)
        linet._save_recommendation_session = lambda owner_key, payload: saved_reco.__setitem__(owner_key, payload)
        linet._search_current_notebook_restaurants = lambda **kwargs: {
            "rows": [
                {
                    "name": "赤峰拉麵研究室",
                    "addr": "台北市大同區赤峰街1號",
                    "link": "https://maps.example.com/ramen",
                    "dish": "雞白湯拉麵",
                    "comment": "湯頭濃郁",
                    "post_url": "",
                }
            ],
            "notebook": {"notebook_name": "本月晚餐名單"},
        }
        linet._query_google_recommendations = lambda msg, limit=3: []

        recommendation_flex = linet._build_recommendation_reply(
            "台北有甚麼好吃的？",
            "u",
            source_type="user",
            search_keywords=["台北", "拉麵"],
        )
        recommendation_contents = recommendation_flex.contents.as_json_dict()
        body_texts = [item.get("text", "") for item in recommendation_contents["body"]["contents"] if item["type"] == "text"]
        footer_labels = [item["action"]["label"] for item in recommendation_contents["footer"]["contents"]]
        assert "「本月晚餐名單」裡可能有" in body_texts
        assert "• 赤峰拉麵研究室" in body_texts
        assert "推薦餐點：雞白湯拉麵" in body_texts
        assert "打開食記" in footer_labels

        saved_reco.clear()
        need_location_reply = linet._build_recommendation_reply(
            "泰式料理",
            "u",
            source_type="user",
            search_keywords=["泰式料理"],
        )
        assert isinstance(need_location_reply, linet.TextSendMessage)
        assert "位置資訊" in need_location_reply.text

        saved_reco["user:u"] = {"location_hints": ["台北市"], "search_keywords": ["台北市"]}
        followup_flex = linet._build_recommendation_reply(
            "泰式料理",
            "u",
            source_type="user",
            search_keywords=["泰式料理"],
        )
        followup_contents = followup_flex.contents.as_json_dict()
        followup_body_texts = [item.get("text", "") for item in followup_contents["body"]["contents"] if item["type"] == "text"]
        assert "• 赤峰拉麵研究室" in followup_body_texts
    finally:
        linet._search_current_notebook_restaurants = original_search_current
        linet._query_google_recommendations = original_google_recommend
        linet._get_recommendation_session = original_get_reco
        linet._save_recommendation_session = original_save_reco

    manager = myHuggin.HugginManager()
    original_create = manager._create_completion_with_model_fallback
    original_gemini_json = manager._gemini_generate_json
    original_log = manager._log_usage
    try:
        manager.api_key = "hf-test"
        manager.gemini_api_key = "test-key"
        manager._create_completion_with_model_fallback = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("Error code: 402 - depleted your monthly included credits"))
        manager._gemini_generate_json = lambda prompt: {
            "intent": "recommendation",
            "is_food_related": True,
            "name_like": False,
            "restaurants": [],
            "search_keywords": ["台北", "拉麵"],
            "reply": "汪，先幫你從食記找找看！",
        }
        manager._log_usage = lambda *args, **kwargs: None
        dialogue = manager.analyze_food_dialogue("台北有什麼好吃的？", line_user_id="U00000000000000000000000000000001")
        assert dialogue["intent"] == "recommendation"
        assert dialogue["search_keywords"] == ["台北", "拉麵"]
        assert dialogue["reply"] == "汪，先幫你從食記找找看！"
    finally:
        manager._create_completion_with_model_fallback = original_create
        manager._gemini_generate_json = original_gemini_json
        manager._log_usage = original_log

    draw_flex = tanchigou_draw._build_draw_result_flex(
        [
            {
                "shop_name": "中和在地早餐老店",
                "address": "新北市中和區連勝街8號",
                "gmap_link": "https://maps.example.com/go",
                "post_url": "https://instagram.example.com/post/1",
                "latitude": "25.001",
                "longtitude": "121.500",
                "google_rating": "4.4",
                "google_review": "好評：蛋餅酥香；負評：尖峰時段需排隊",
                "user_review": "奶茶順口，蛋餅很可以。",
            }
        ],
        notebook_id="group:abc",
    )
    draw_contents = draw_flex.contents.as_json_dict()
    body_texts = [item.get("text", "") for item in draw_contents["body"]["contents"] if item["type"] == "text"]
    footer_labels = [item["action"]["label"] for item in draw_contents["footer"]["contents"]]
    footer_uris = [item["action"].get("uri", "") for item in draw_contents["footer"]["contents"]]
    assert "Google星等" in body_texts
    assert "評價" in body_texts
    assert "你的評價" in body_texts
    assert footer_labels == ["直接出發", "原始PO文", "看食記", "重抽一次"]
    assert "https://twtools.xyz/u/redirect?lat=25.001&lng=121.500&notebook_id=group:abc" in footer_uris

    map_flex = linet._build_google_map_flex(
        "https://maps.example.com/go",
        "中和在地早餐老店",
        food_journal_url="https://twtools.xyz/u/redirect?lat=25.001&lng=121.500&notebook_id=group:abc",
    )
    map_contents = map_flex.contents.as_json_dict()
    map_labels = [item["action"]["label"] for item in map_contents["body"]["contents"] if item["type"] == "button"]
    map_colors = [item.get("color", "") for item in map_contents["body"]["contents"] if item["type"] == "button"]
    assert map_labels[:2] == ["在 Google 地圖打開", "詳細資訊"]
    assert map_colors[:2] == [linet.FLEX_COLOR_MAP_BUTTON, linet.FLEX_COLOR_JOURNAL_BUTTON]

    web_app = web_main.app
    with web_app.test_request_context("/u/direct?notebook_id=group:Ca8fc2613fb45ebb64f97973dfa4d1f1b&via=bot_open"):
        response = web_main.user_direct()
        assert response.status_code == 302
        location = response.location or response.headers.get("Location", "")
        assert "/u/redirect?" in location
        assert "notebook_id=group%3ACa8fc2613fb45ebb64f97973dfa4d1f1b" in location or "notebook_id=group:Ca8fc2613fb45ebb64f97973dfa4d1f1b" in location
    assert "via=bot_open" in location

    original_fetch_random = tanchigou_draw._fetch_random_shop_candidates
    original_get_draw_state = tanchigou_draw._get_draw_state
    original_save_draw_state = tanchigou_draw._save_draw_state
    original_delete_draw_state = tanchigou_draw._delete_draw_state
    original_resolve_draw_table_name = tanchigou_draw._resolve_draw_table_name
    original_sample = tanchigou_draw.random.sample
    try:
        captured = {}
        tanchigou_draw._resolve_draw_table_name = lambda user_id, notebook_id="": "g_group_alt_table" if notebook_id == "group:alt" else user_id
        def _fake_fetch_random_shop_candidates(table_name, limit=30):
            captured["table_name"] = table_name
            return [
                {"shop_name": "A", "address": "addr", "gmap_link": "", "post_url": "", "latitude": "25", "longtitude": "121"}
            ]
        tanchigou_draw._fetch_random_shop_candidates = _fake_fetch_random_shop_candidates
        tanchigou_draw._get_draw_state = lambda session_key: None
        tanchigou_draw._save_draw_state = lambda session_key, payload: captured.setdefault("session_key", session_key)
        tanchigou_draw._delete_draw_state = lambda session_key: None
        tanchigou_draw.random.sample = lambda pool, count: list(pool)[:count]

        draw_reply = tanchigou_draw.handle_group_draw_command("g_default_table", {"action": "draw", "count": 1}, notebook_id="group:alt")
        assert captured["table_name"] == "g_group_alt_table"
        assert captured["session_key"] == "draw:group:alt"
        assert getattr(draw_reply, "alt_text", "").startswith("抽籤結果")
    finally:
        tanchigou_draw._fetch_random_shop_candidates = original_fetch_random
        tanchigou_draw._get_draw_state = original_get_draw_state
        tanchigou_draw._save_draw_state = original_save_draw_state
        tanchigou_draw._delete_draw_state = original_delete_draw_state
        tanchigou_draw._resolve_draw_table_name = original_resolve_draw_table_name
        tanchigou_draw.random.sample = original_sample

    print("RESULT=PASS: group command and URL rules")


if __name__ == "__main__":
    main()
