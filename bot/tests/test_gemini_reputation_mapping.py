import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import linet


def _post_data():
    return {
        "評語": "排骨外酥內嫩，滷肉飯香氣很足。",
        "推薦餐點": "排骨飯、滷肉飯",
    }


def test_gemini_summary_is_the_only_public_google_reputation():
    data = _post_data()

    linet._merge_conclusion_with_google(
        data,
        {
            "rating": "4.4",
            "good_review": "排骨酥脆，飲料便宜。",
            "bad_review": "尖峰時段服務不穩定。",
            "google_gemini_summary": "顧客喜歡酥脆排骨與古早味餐點，部分評論提到服務偶爾不穩定。",
            "google_gemini_summary_source": "review",
            "google_gemini_disclosure": "摘要由 Gemini 生成",
        },
    )

    assert data["Google評價"] == "顧客喜歡酥脆排骨與古早味餐點，部分評論提到服務偶爾不穩定。"
    assert data["google_gemini_summary"] == data["Google評價"]
    assert data["google_gemini_summary_source"] == "review"
    assert data["google_gemini_disclosure"] == "摘要由 Gemini 生成"
    assert data["google_good_review"] == "排骨酥脆，飲料便宜。"
    assert data["google_bad_review"] == "尖峰時段服務不穩定。"
    assert data["detail_json"]["google_gemini_summary"] == data["Google評價"]
    assert data["detail_json"]["google_gemini_summary_source"] == "review"


def test_missing_gemini_summary_does_not_fall_back_to_good_or_bad_reviews():
    data = _post_data()

    linet._merge_conclusion_with_google(
        data,
        {
            "rating": "4.4",
            "good_review": "排骨酥脆。",
            "bad_review": "尖峰時段需等候。",
        },
    )

    assert data["Google評價"] == ""
    assert data["google_gemini_summary"] == ""
    assert data["google_good_review"] == "排骨酥脆。"
    assert data["google_bad_review"] == "尖峰時段需等候。"
    assert data["detail_json"]["google_gemini_summary"] == ""
