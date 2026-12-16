import json
from argparse import Namespace
from pathlib import Path

from bad_super import build_stable_id, classify_reviews, is_ai_candidate, ReviewRecord


def make_review(text: str, rating: float | None, review_id: str = "r1") -> ReviewRecord:
    return ReviewRecord(id=review_id, rating=rating, text=text, author="", time="", source="test")


def test_four_star_positive_not_sent_to_ai():
    review = make_review("環境舒服，餐點不錯。", 4, "a")
    assert is_ai_candidate(review) == (False, "high_rating_without_risk")


def test_one_star_long_text_sent_to_ai():
    review = make_review("整體體驗很差，等很久而且店家完全沒有處理問題。", 1, "b")
    should_send, reason = is_ai_candidate(review)
    assert should_send is True
    assert reason == "low_rating_long_text" or reason.startswith("high_risk_keyword:")


def test_keyword_cockroach_sent_to_ai():
    review = make_review("餐點裡有蟑螂，真的很噁心。", 3, "c")
    should_send, reason = is_ai_candidate(review)
    assert should_send is True
    assert reason.startswith("high_risk_keyword:hygiene:")


def test_short_lan_not_super_bad_by_default(tmp_path):
    path = tmp_path / "reviews.jsonl"
    path.write_text(json.dumps({"id": "d", "rating": 1, "text": "爛", "author": "", "time": "", "source": "test"}, ensure_ascii=False) + "\n", encoding="utf-8")
    result = classify_reviews(
        Namespace(
            reviews_jsonl=str(path),
            output_dir=str(tmp_path / "out"),
            cache_path=str(tmp_path / "cache.json"),
            batch_size=25,
            max_text_chars=600,
            codex_bin="codex",
            codex_model=None,
            dry_run=False,
            no_ai=True,
            debug_dir=None,
        )
    )
    row = result["rows"][0]
    assert row["super_bad"] is False


def test_empty_review_skipped(tmp_path):
    path = tmp_path / "reviews.jsonl"
    path.write_text(json.dumps({"id": "e", "rating": 1, "text": "   ", "author": "", "time": "", "source": "test"}, ensure_ascii=False) + "\n", encoding="utf-8")
    result = classify_reviews(
        Namespace(
            reviews_jsonl=str(path),
            output_dir=str(tmp_path / "out"),
            cache_path=str(tmp_path / "cache.json"),
            batch_size=25,
            max_text_chars=600,
            codex_bin="codex",
            codex_model=None,
            dry_run=False,
            no_ai=True,
            debug_dir=None,
        )
    )
    assert result["summary"]["skipped_empty"] == 1


def test_stable_id_length_is_16():
    review_id = build_stable_id("評論文字", 1, "2024-01-01")
    assert len(review_id) == 16


def test_no_ai_mode_outputs_results_json(tmp_path):
    reviews_path = tmp_path / "reviews.jsonl"
    output_dir = tmp_path / "out"
    reviews_path.write_text(
        "\n".join(
            [
                json.dumps({"id": "f1", "rating": 1, "text": "餐點裡有蟑螂，店家不處理", "author": "", "time": "", "source": "test"}, ensure_ascii=False),
                json.dumps({"id": "f2", "rating": 5, "text": "很好吃", "author": "", "time": "", "source": "test"}, ensure_ascii=False),
            ]
        ) + "\n",
        encoding="utf-8",
    )
    result = classify_reviews(
        Namespace(
            reviews_jsonl=str(reviews_path),
            output_dir=str(output_dir),
            cache_path=str(tmp_path / "cache.json"),
            batch_size=25,
            max_text_chars=600,
            codex_bin="codex",
            codex_model=None,
            dry_run=False,
            no_ai=True,
            debug_dir=None,
        )
    )
    from bad_super import write_outputs

    write_outputs(output_dir, result)
    assert (output_dir / "results.json").exists()


def test_review_suspicion_summary_flags_generic_five_star_burst(tmp_path):
    reviews_path = tmp_path / "reviews.jsonl"
    rows = []
    for idx in range(18):
        rows.append({"id": f"p{idx}", "rating": 5, "text": "餐點美味，服務親切，值得推薦", "author": "", "time": "2026-07-10", "source": "test"})
    for idx in range(18):
        rows.append({"id": f"q{idx}", "rating": 5, "text": "環境舒適，餐點美味，值得推薦", "author": "", "time": "2026-07-11", "source": "test"})
    rows.append({"id": "bad1", "rating": 2, "text": "候位時間太久，現場安排很混亂。", "author": "", "time": "2026-07-11", "source": "test"})
    reviews_path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")

    result = classify_reviews(
        Namespace(
            reviews_jsonl=str(reviews_path),
            output_dir=str(tmp_path / "out"),
            cache_path=str(tmp_path / "cache.json"),
            batch_size=25,
            max_text_chars=600,
            codex_bin="codex",
            codex_model=None,
            dry_run=False,
            no_ai=True,
            debug_dir=None,
        )
    )

    summary = result["summary"]
    assert summary["review_suspicion_score"] >= 4
    assert any("短時間" in reason for reason in summary["review_suspicion_reasons"])
    assert any("空泛" in reason for reason in summary["review_suspicion_reasons"])
