import json
import subprocess
import sys
from pathlib import Path

from scripts.run_google_low_reviews_pipeline import (
    build_rule_fallback_results,
    scraper_python,
    summarize_results,
)


def test_scraper_python_prefers_scraper_virtualenv(tmp_path):
    scraper_dir = tmp_path / "scraper"
    venv_bin = scraper_dir / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    python_path = venv_bin / "python"
    python_path.write_text("#!/bin/sh\n", encoding="utf-8")
    python_path.chmod(0o755)

    assert scraper_python(scraper_dir) == str(python_path)


def test_scraper_python_falls_back_to_python3(tmp_path):
    scraper_dir = tmp_path / "scraper"
    scraper_dir.mkdir()

    assert scraper_python(scraper_dir) == "python3"


def test_rule_fallback_marks_low_rating_review_when_ai_fails(tmp_path):
    reviews_jsonl = tmp_path / "reviews.jsonl"
    reviews_jsonl.write_text(
        "\n".join(
            [
                json.dumps({"id": "r1", "rating": 5, "text": "好吃"}),
                json.dumps({"id": "r2", "rating": 2, "text": "等很久，服務也不好"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    results_json = tmp_path / "bad_super" / "results.json"

    build_rule_fallback_results(reviews_jsonl, results_json, "codex model unsupported")

    report = summarize_results(results_json)
    assert report["summary"]["total_reviews"] == 2
    assert report["summary"]["super_bad_count"] == 1
    assert report["super_bad_rows"][0]["id"] == "r2"
    assert report["super_bad_rows"][0]["category"] == "low_rating"


def test_pipeline_falls_back_to_low_rating_results_when_bad_super_fails(tmp_path):
    scraper_output = tmp_path / "google_reviews.json"
    scraper_output.write_text(
        json.dumps(
            [
                {"review_id": "r1", "rating": 5, "text": "很好吃"},
                {"review_id": "r2", "rating": 1, "text": "肉有異味，現場處理也不好"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    failing_bad_super = tmp_path / "failing_bad_super.py"
    failing_bad_super.write_text("raise SystemExit(7)\n", encoding="utf-8")
    output_dir = tmp_path / "run"

    result = subprocess.run(
        [
            sys.executable,
            "scripts/run_google_low_reviews_pipeline.py",
            "--target",
            "https://maps.app.goo.gl/example",
            "--scraper-dir",
            str(tmp_path),
            "--skip-scrape",
            "--scraper-output",
            str(scraper_output),
            "--bad-super-py",
            str(failing_bad_super),
            "--output-dir",
            str(output_dir),
        ],
        cwd=Path(__file__).resolve().parent.parent,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0
    assert "bad_super_fallback=rule_low_rating" in result.stdout
    payload = json.loads((output_dir / "bad_super" / "results.json").read_text(encoding="utf-8"))
    assert payload["summary"]["super_bad_count"] == 1
    assert payload["rows"][1]["super_bad"] is True
