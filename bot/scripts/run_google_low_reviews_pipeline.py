from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
CONVERTER_PATH = ROOT_DIR / "scripts" / "convert_grsp_to_jsonl.py"


def default_output_dir() -> str:
    return f"./super_bad_runs/run_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}"


def write_generated_config(output_dir: Path, target: str, sort: str, max_reviews: int) -> Path:
    config_path = output_dir / "config.generated.yaml"
    yaml_text = (
        "headless: true\n"
        f"sort_by: {sort}\n"
        f"max_reviews: {max_reviews}\n"
        "download_images: false\n"
        "backup_to_json: true\n"
        f"json_path: {output_dir / 'google_reviews.json'}\n"
        f"db_path: {output_dir / 'reviews.db'}\n"
        "businesses:\n"
        f"  - url: {json.dumps(target, ensure_ascii=False)}\n"
        "    custom_params:\n"
        '      source: "Google Maps"\n'
    )
    config_path.write_text(yaml_text, encoding="utf-8")
    return config_path


def inspect_scraper(scraper_dir: Path) -> dict[str, Any]:
    readme = scraper_dir / "README.md"
    start_py = scraper_dir / "start.py"
    modules_dir = scraper_dir / "modules"
    result = {
        "readme_exists": readme.exists(),
        "start_exists": start_py.exists(),
        "modules_exists": modules_dir.exists(),
        "supports_config_arg": False,
        "config_arg": "",
    }
    if not start_py.exists():
        return result
    text = start_py.read_text(encoding="utf-8", errors="ignore")
    for token in ["--config", "--config-file", "--settings", "--yaml"]:
        if token in text:
            result["supports_config_arg"] = True
            result["config_arg"] = token
            break
    if not result["supports_config_arg"] and readme.exists():
        readme_text = readme.read_text(encoding="utf-8", errors="ignore")
        for token in ["--config", "--config-file", "--settings", "--yaml"]:
            if token in readme_text:
                result["supports_config_arg"] = True
                result["config_arg"] = token
                break
    return result


def copy_scraper_workdir(scraper_dir: Path, target_dir: Path) -> Path:
    workdir = target_dir / "scraper_workdir"
    if workdir.exists():
        shutil.rmtree(workdir)

    def ignore(directory: str, names: list[str]) -> set[str]:
        ignored = {".git", ".venv", "venv", "__pycache__", "node_modules"}
        for name in names:
            full = Path(directory) / name
            if full.suffix.lower() in {".db", ".sqlite", ".zip"}:
                ignored.add(name)
            elif full.is_file():
                try:
                    if full.stat().st_size > 25 * 1024 * 1024:
                        ignored.add(name)
                except OSError:
                    pass
        return ignored

    shutil.copytree(scraper_dir, workdir, ignore=ignore)
    return workdir


def run_subprocess(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, text=True, capture_output=True, check=False)


def scraper_python(scraper_dir: Path) -> str:
    venv_python = scraper_dir / ".venv" / "bin" / "python"
    if venv_python.exists():
        return str(venv_python)
    return "python3"


def find_scraper_output(output_dir: Path, workdir: Path | None = None) -> Path:
    candidates = [
        output_dir / "google_reviews.json",
        output_dir / "reviews.db",
    ]
    if workdir:
        candidates.extend(
            [
                workdir / "google_reviews.json",
                workdir / "reviews.db",
            ]
        )
    for path in candidates:
        if path.exists():
            return path
    extra = sorted(
        [
            path
            for path in output_dir.glob("*")
            if path.suffix.lower() in {".json", ".csv", ".db", ".sqlite"}
        ],
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    if extra:
        return extra[0]
    raise FileNotFoundError("Scraper finished but no JSON/CSV/DB output was found")


def summarize_results(results_path: Path) -> dict[str, Any]:
    payload = json.loads(results_path.read_text(encoding="utf-8"))
    rows = payload.get("rows", [])
    super_bad_rows = [row for row in rows if row.get("super_bad")]
    return {
        "summary": payload.get("summary", {}),
        "super_bad_rows": super_bad_rows[:5],
    }


def load_jsonl_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if isinstance(item, dict):
            rows.append(item)
    return rows


def build_rule_fallback_results(reviews_jsonl: Path, results_json: Path, failure_reason: str) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    super_bad_count = 0
    for review in load_jsonl_rows(reviews_jsonl):
        rating = review.get("rating")
        try:
            rating_value = float(rating) if rating is not None else None
        except (TypeError, ValueError):
            rating_value = None
        text = str(review.get("text") or "").strip()
        is_low_rating = bool(text) and rating_value is not None and rating_value <= 2.0
        if is_low_rating:
            super_bad_count += 1
        rows.append(
            {
                "id": str(review.get("id") or ""),
                "rating": rating,
                "text": text,
                "author": str(review.get("author") or ""),
                "time": str(review.get("time") or ""),
                "source": str(review.get("source") or ""),
                "super_bad": is_low_rating,
                "score": 7 if is_low_rating else 0,
                "category": "low_rating" if is_low_rating else "none",
                "reason": (
                    "AI 分類失敗，先保留低星評論供差評警告。"
                    if is_low_rating
                    else ""
                ),
                "method": "rule_fallback",
            }
        )
    payload = {
        "summary": {
            "total_reviews": len(rows),
            "super_bad_count": super_bad_count,
            "fallback": "rule_low_rating",
            "fallback_reason": str(failure_reason or "")[-500:],
        },
        "rows": rows,
    }
    results_json.parent.mkdir(parents=True, exist_ok=True)
    results_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Google Maps low reviews to super bad pipeline")
    parser.add_argument("--target", required=True)
    parser.add_argument("--scraper-dir", required=True)
    parser.add_argument("--max-reviews", type=int, default=50)
    parser.add_argument("--sort", choices=["newest", "highest", "lowest", "relevance"], default="lowest")
    parser.add_argument("--output-dir", default=default_output_dir())
    parser.add_argument("--bad-super-py", default="./bad_super.py")
    parser.add_argument("--batch-size", type=int, default=25)
    parser.add_argument("--max-text-chars", type=int, default=600)
    parser.add_argument("--codex-model")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-scrape", action="store_true")
    parser.add_argument("--scraper-output")
    parser.add_argument("--keep-author", action="store_true")
    parser.add_argument("--no-ai", action="store_true")
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    config_path = write_generated_config(output_dir, args.target, args.sort, args.max_reviews)

    bad_super_py = Path(args.bad_super_py)
    if not bad_super_py.exists():
        raise FileNotFoundError(f"bad_super.py not found: {bad_super_py}")

    if args.dry_run:
        print(f"config={config_path}")
        return 0

    scraper_output_path: Path | None = Path(args.scraper_output) if args.scraper_output else None
    workdir: Path | None = None
    if not args.skip_scrape:
        scraper_dir = Path(args.scraper_dir)
        if not scraper_dir.exists():
            raise FileNotFoundError(
                "google-reviews-scraper-pro not found.\n"
                "Please run:\n"
                "git clone https://github.com/georgekhananaev/google-reviews-scraper-pro.git"
            )
        start_py = scraper_dir / "start.py"
        if not start_py.exists():
            raise FileNotFoundError(f"scraper start.py not found: {start_py}")

        inspection = inspect_scraper(scraper_dir)
        scraper_py = scraper_python(scraper_dir)
        if inspection["supports_config_arg"]:
            cmd = [scraper_py, "start.py", inspection["config_arg"], str(config_path)]
            result = run_subprocess(cmd, cwd=scraper_dir)
            if result.returncode != 0:
                raise RuntimeError(f"scraper failed:\nstderr(last2000)=\n{result.stderr[-2000:]}")
        else:
            workdir = copy_scraper_workdir(scraper_dir, output_dir)
            shutil.copy2(config_path, workdir / "config.yaml")
            cmd = [scraper_py, "start.py"]
            result = run_subprocess(cmd, cwd=workdir)
            if result.returncode != 0:
                raise RuntimeError(f"scraper failed:\nstderr(last2000)=\n{result.stderr[-2000:]}")
        scraper_output_path = find_scraper_output(output_dir, workdir=workdir)
    else:
        if not scraper_output_path or not scraper_output_path.exists():
            raise FileNotFoundError("--skip-scrape requires --scraper-output pointing to an existing JSON/CSV/DB file")

    reviews_jsonl = output_dir / "reviews.jsonl"
    convert_cmd = ["python3", str(CONVERTER_PATH), "--input", str(scraper_output_path), "--output", str(reviews_jsonl)]
    if not args.keep_author:
        convert_cmd.append("--anonymize-author")
    convert_result = run_subprocess(convert_cmd, cwd=ROOT_DIR)
    if convert_result.returncode != 0:
        raise RuntimeError(f"convert_grsp_to_jsonl failed:\nstderr(last2000)=\n{convert_result.stderr[-2000:]}")

    results_json = ""
    results_csv = ""
    summary = {}
    super_bad_preview: list[dict[str, Any]] = []
    if not args.no_ai:
        bad_super_dir = output_dir / "bad_super"
        bad_super_cmd = [
            "python3",
            str(bad_super_py),
            "--reviews-jsonl", str(reviews_jsonl),
            "--output-dir", str(bad_super_dir),
            "--batch-size", str(args.batch_size),
            "--max-text-chars", str(args.max_text_chars),
        ]
        if args.codex_model:
            bad_super_cmd.extend(["--codex-model", str(args.codex_model)])
        bad_super_result = run_subprocess(bad_super_cmd, cwd=ROOT_DIR)
        if bad_super_result.returncode != 0:
            failure_reason = bad_super_result.stderr[-2000:] or bad_super_result.stdout[-2000:]
            results_json = str(bad_super_dir / "results.json")
            results_csv = ""
            build_rule_fallback_results(reviews_jsonl, Path(results_json), failure_reason)
            print("bad_super_fallback=rule_low_rating")
        else:
            results_json = str(bad_super_dir / "results.json")
            results_csv = str(bad_super_dir / "results.csv")
        report = summarize_results(Path(results_json))
        summary = report["summary"]
        super_bad_preview = report["super_bad_rows"]

    print(f"reviews_jsonl={reviews_jsonl}")
    if results_json:
        print(f"results_json={results_json}")
        print(f"results_csv={results_csv}")
        print(f"total_reviews={summary.get('total_reviews', 0)}")
        print(f"super_bad_count={summary.get('super_bad_count', 0)}")
        print("super_bad_preview=" + json.dumps(super_bad_preview, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
