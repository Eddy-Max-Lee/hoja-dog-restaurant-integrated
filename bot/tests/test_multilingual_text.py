"""AI input preparation must preserve the language of restaurant sources."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from myGemini import GeminiManager
from myHuggin import HugginManager


@pytest.mark.parametrize("manager_class", [HugginManager, GeminiManager])
@pytest.mark.parametrize("text", [
    "臺灣餐廳：𠮷野家，牛肉飯！",
    "ゆふいんベアーズ・ラーメンがおいしい。",
    "서울 맛집, 김치찌개 추천!",
    "ร้านอาหารไทย ต้มยำกุ้ง อร่อย",
    "مطعم لبناني، حمص وشاورما",
    "מסעדה טעימה בירושלים",
    "दिल्ली का रेस्तराँ, स्वादिष्ट खाना",
    "ঢাকার রেস্তোরাঁ সুস্বাদু খাবার",
    "Ресторан Москва — вкусный борщ",
    "Ελληνικό εστιατόριο, νόστιμο φαγητό",
    "Café français, crème brûlée; Straße, piñata, ação",
    "Quán phở Việt Nam, bún bò Huế",
    "Restoran Indonesia, nasi goreng; İstanbul kebabı",
    "Cafe\u0301, हिन्दी, فارسی می\u200cخواهم, 👩\u200d🍳 🍜",
    "店名：Café ☕\n地址：東京都 1-2-3\t價格：€20 / ฿200",
    "",
])
def test_ai_input_preserves_unicode(manager_class, text):
    manager = manager_class.__new__(manager_class)
    prepare = getattr(manager, f"_{manager_class.__name__}__filter_str")
    assert prepare(text) == text


def test_food_classification_sends_original_multilingual_source(monkeypatch):
    manager = HugginManager.__new__(HugginManager)
    manager.model = "test-model"
    source = "ゆふいんベアーズ\nร้านอาหารไทย — Café\u0301\n서울 맛집 مطعم لبناني"
    sent = []

    def capture_request(endpoint, messages, **kwargs):
        sent.extend(messages)
        return {"is_food_related": True, "reason": "餐廳介紹", "confidence": 0.99}

    monkeypatch.setattr(manager, "_agicto_chat_json", capture_request)
    result = manager.classify_food_content(source)

    assert result["is_food_related"] is True
    assert source in sent[-1]["content"]
