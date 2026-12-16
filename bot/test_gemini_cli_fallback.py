import sys
import unittest
from unittest.mock import patch

sys.path.append("/code/hoja_dog_integrated/bot/src")

from myHuggin import HugginManager


class _DummyClient:
    pass


def _hf_completion(content: str):
    class _Message:
        def __init__(self, value):
            self.content = value

    class _Choice:
        def __init__(self, value):
            self.message = _Message(value)

    class _Completion:
        def __init__(self, value):
            self.choices = [_Choice(value)]
            self.usage = None

    return _Completion(content)


def _make_manager():
    manager = HugginManager.__new__(HugginManager)
    manager.model = "Qwen/Qwen2.5-14B-Instruct"
    manager.gemini_cli_model = "gemini-3-flash-preview"
    manager.gemini_cli_enabled = True
    manager.gemini_api_key = ""
    manager.openai_api_key = ""
    manager.api_key = "hf-token"
    manager.backup_api_key = ""
    manager.gemini_model = "gemini-2.5-flash"
    manager.high_tier_guide = ""
    manager.prompt_v5 = (
        '請只輸出JSON，不要輸出其他文字。'
        '{"店家名稱":"","店家地址":"","評語":"","推薦餐點":"","預約方式":"","Google評價":""}'
    )
    manager._log_usage = lambda *args, **kwargs: None
    manager._log_cli_usage = lambda *args, **kwargs: None
    manager._build_client_and_model = lambda requested_model=None: (_DummyClient(), manager.model)
    manager._build_client_and_model_with_key = lambda requested_model=None, api_key=None: (_DummyClient(), manager.model)
    manager._create_completion_with_model_fallback = lambda client, **kwargs: _hf_completion(
        '{"店家名稱":"Qwen店","店家地址":"台北市中山區南京東路一段1號","評語":"Qwen摘要","推薦餐點":"牛肉麵","預約方式":"02-12345678","Google評價":"不知道"}'
    )
    return manager


class GeminiCliFallbackTest(unittest.TestCase):
    def test_init_reads_gemini_cli_enabled_from_global_config(self):
        with patch.object(HugginManager, "_ensure_usage_table", return_value=None), patch.object(
            HugginManager, "_get_global_config", side_effect=lambda key: "0" if key == "gemini_cli_enabled" else ""
        ), patch.object(HugginManager, "_load_high_tier_guide", return_value=""):
            manager = HugginManager()

        self.assertFalse(manager.gemini_cli_enabled)

    def test_get_huggin_reply_prefers_gemini_cli(self):
        manager = _make_manager()

        with patch.object(
            manager,
            "classify_food_content",
            return_value={"is_food_related": True, "reason": "餐廳介紹", "confidence": 0.99},
            create=True,
        ), patch.object(
            manager,
            "_gemini_cli_generate_json",
            return_value={
                "店家名稱": "CLI店",
                "店家地址": "台北市大安區忠孝東路四段100號",
                "評語": "CLI摘要",
                "推薦餐點": "提拉米蘇",
                "預約方式": "02-23456789",
                "Google評價": "不知道",
            },
            create=True,
        ), patch.object(
            manager,
            "_create_completion_with_model_fallback",
            side_effect=AssertionError("HF fallback should not be used when Gemini CLI succeeds"),
        ):
            summary, payload = manager.getHugginReply("這是一篇餐廳介紹", line_user_id="U123")

        self.assertEqual(payload["店家名稱"], "CLI店")
        self.assertIn("CLI店", summary)
        self.assertIn("CLI摘要", summary)

    def test_get_huggin_reply_falls_back_to_qwen_when_gemini_cli_fails(self):
        manager = _make_manager()

        with patch.object(
            manager,
            "classify_food_content",
            return_value={"is_food_related": True, "reason": "餐廳介紹", "confidence": 0.99},
            create=True,
        ), patch.object(
            manager,
            "_gemini_cli_generate_json",
            side_effect=RuntimeError("gemini cli unavailable"),
            create=True,
        ):
            summary, payload = manager.getHugginReply("這是一篇餐廳介紹", line_user_id="U123")

        self.assertEqual(payload["店家名稱"], "Qwen店")
        self.assertIn("Qwen摘要", summary)

    def test_classify_food_content_prefers_gemini_cli(self):
        manager = _make_manager()

        with patch.object(
            manager,
            "_gemini_cli_generate_json",
            return_value={
                "is_food_related": False,
                "reason": "這是一個裝修服務頁，不是餐廳或美食介紹。",
                "confidence": 0.98,
            },
            create=True,
        ), patch.object(
            manager,
            "_create_completion_with_model_fallback",
            side_effect=AssertionError("HF fallback should not be used when Gemini CLI succeeds"),
        ):
            result = manager.classify_food_content("這是弱電施工服務介紹", platform_name="網站文章", line_user_id="U123")

        self.assertFalse(result["is_food_related"])
        self.assertIn("裝修服務頁", result["reason"])

    def test_get_huggin_reply_blocks_non_food_content_before_summary(self):
        manager = _make_manager()

        with patch.object(
            manager,
            "classify_food_content",
            return_value={"is_food_related": False, "reason": "非美食內容", "confidence": 0.99},
            create=True,
        ), patch.object(
            manager,
            "_create_completion_with_model_fallback",
            side_effect=AssertionError("summary generation should not run for non-food content"),
        ):
            summary, payload = manager.getHugginReply("這是一篇水電維修服務文", line_user_id="U123")

        self.assertIn("這篇貼文跟美食無關", summary)
        self.assertEqual(payload, {})

    def test_extract_restaurant_candidates_prefers_gemini_cli(self):
        manager = _make_manager()

        with patch.object(
            manager,
            "_gemini_cli_generate_json",
            return_value={
                "restaurants": [
                    {"name": "CLI A", "address": "台北市信義區市府路1號", "comment": "好吃", "dishes": "鬆餅"},
                    {"name": "CLI B", "address": "台北市松山區八德路1號", "comment": "不錯", "dishes": "咖啡"},
                ]
            },
            create=True,
        ), patch.object(
            manager,
            "_create_completion_with_model_fallback",
            side_effect=AssertionError("HF fallback should not be used when Gemini CLI succeeds"),
        ):
            rows = manager.extract_restaurant_candidates("兩家餐廳介紹", max_count=8, line_user_id="U123")

        self.assertEqual([row["name"] for row in rows], ["CLI A", "CLI B"])

    def test_analyze_food_dialogue_falls_back_to_qwen_when_gemini_cli_fails(self):
        manager = _make_manager()

        with patch.object(
            manager,
            "_gemini_cli_generate_json",
            side_effect=RuntimeError("gemini cli unavailable"),
            create=True,
        ), patch.object(
            manager,
            "_create_completion_with_model_fallback",
            return_value=_hf_completion(
                '{"intent":"restaurant_intro","is_food_related":true,"name_like":false,"restaurants":[{"name":"Qwen店","address":"台北市中山區南京東路一段1號","comment":"文章整理","dishes":"牛肉麵"}],"search_keywords":[],"reply":"汪，我幫你抓到店了"}'
            ),
        ):
            result = manager.analyze_food_dialogue("幫我看看這家餐廳", line_user_id="U123")

        self.assertEqual(result["intent"], "restaurant_intro")
        self.assertEqual(result["restaurants"][0]["name"], "Qwen店")
        self.assertEqual(result["reply"], "汪，我幫你抓到店了")


if __name__ == "__main__":
    unittest.main()
