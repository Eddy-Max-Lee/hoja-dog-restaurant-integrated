#!/usr/bin/env python3
import sys

sys.path.append("/code/hoja_dog_integrated/bot/src")

from linet import REVIEW_MAX_LEN, _merge_conclusion_with_google


def main():
    data = {
        "評語": "這是一段非常長的原始貼文評語" * 20,
    }
    google_meta = {
        "rating": "4.8",
        "good_review": "好評內容" * 20,
        "bad_review": "差評內容" * 20,
    }
    merged = _merge_conclusion_with_google(data, google_meta)
    assert len(merged) <= REVIEW_MAX_LEN
    assert len(data["評語"]) <= REVIEW_MAX_LEN
    assert len(data["conclusion"]) <= REVIEW_MAX_LEN

    short_data = {"評語": "好吃"}
    short_meta = {"rating": "4.5", "good_review": "服務好", "bad_review": "稍貴"}
    short_merged = _merge_conclusion_with_google(short_data, short_meta)
    assert len(short_merged) <= REVIEW_MAX_LEN
    assert len(short_merged) > 0
    assert not short_merged.startswith("綜合評語：")
    assert not short_merged.endswith("...")

    print("RESULT=PASS: merged review is limited to 120 chars")


if __name__ == "__main__":
    main()
