from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any


TEXT_FIELDS = ["text", "review_text", "comment", "description", "content"]
RATING_FIELDS = ["rating", "stars", "score"]
ID_FIELDS = ["review_id", "id"]
AUTHOR_FIELDS = ["author", "reviewer", "name", "user_name"]
TIME_FIELDS = ["review_date", "date", "time", "created_at", "created_date"]


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", " ", str(text or ""))


def stable_id(text: str, rating: Any, time_value: Any) -> str:
    payload = f"{normalize_space(text)}|{rating}|{time_value}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def parse_rating(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def choose_text_value(value: Any) -> str:
    if isinstance(value, dict):
        for key in ["zh-TW", "zh-Hant", "zh", "en"]:
            picked = normalize_space(strip_html(value.get(key, "")))
            if picked:
                return picked
        for candidate in value.values():
            picked = normalize_space(strip_html(candidate))
            if picked:
                return picked
        return ""
    if isinstance(value, list):
        for candidate in value:
            picked = choose_text_value(candidate)
            if picked:
                return picked
        return ""
    return normalize_space(strip_html(str(value or "")))


def first_value(row: dict[str, Any], fields: list[str]) -> Any:
    lowered = {str(key).lower(): value for key, value in row.items()}
    for field in fields:
        if field.lower() in lowered:
            return lowered[field.lower()]
    return None


def normalize_record(row: dict[str, Any], anonymize_author: bool = False) -> dict[str, Any] | None:
    text = ""
    for field in TEXT_FIELDS:
        value = first_value(row, [field])
        text = choose_text_value(value)
        if text:
            break
    if not text:
        return None
    rating = parse_rating(first_value(row, RATING_FIELDS))
    author = "" if anonymize_author else normalize_space(str(first_value(row, AUTHOR_FIELDS) or ""))
    time_value = normalize_space(str(first_value(row, TIME_FIELDS) or ""))
    review_id = normalize_space(str(first_value(row, ID_FIELDS) or "")) or stable_id(text, rating, time_value)
    return {
        "id": review_id,
        "rating": rating,
        "text": text,
        "author": author,
        "time": time_value,
        "source": "google_reviews_scraper_pro",
    }


def find_first_list_of_dicts(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list) and all(isinstance(item, dict) for item in payload):
        return payload
    if isinstance(payload, dict):
        for key in ["reviews", "data", "items", "results"]:
            value = payload.get(key)
            if isinstance(value, list) and all(isinstance(item, dict) for item in value):
                return value
        for value in payload.values():
            if isinstance(value, list) and all(isinstance(item, dict) for item in value):
                return value
            if isinstance(value, dict):
                nested = find_first_list_of_dicts(value)
                if nested:
                    return nested
    return []


def load_json_records(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return find_first_list_of_dicts(payload)


def load_csv_records(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def pick_sqlite_table(conn: sqlite3.Connection) -> str:
    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    tables = [str(row[0]) for row in cursor.fetchall()]
    if "reviews" in tables:
        return "reviews"
    for table in tables:
        cols = [str(row[1]).lower() for row in conn.execute(f"PRAGMA table_info('{table}')").fetchall()]
        if any(name in cols for name in TEXT_FIELDS):
            return table
    raise ValueError("No suitable reviews table found in SQLite database")


def load_sqlite_records(path: Path) -> list[dict[str, Any]]:
    uri = f"file:{path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        table = pick_sqlite_table(conn)
        cursor = conn.execute(f"SELECT * FROM '{table}'")
        columns = [str(desc[0]) for desc in cursor.description or []]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    finally:
        conn.close()


def load_records(path: Path) -> list[dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return load_json_records(path)
    if suffix == ".csv":
        return load_csv_records(path)
    if suffix in {".db", ".sqlite"}:
        return load_sqlite_records(path)
    raise ValueError(f"Unsupported input format: {path.suffix}")


def convert_records(records: list[dict[str, Any]], anonymize_author: bool = False) -> tuple[list[dict[str, Any]], int]:
    written_rows = []
    skipped_empty = 0
    for row in records:
        normalized = normalize_record(row, anonymize_author=anonymize_author)
        if not normalized:
            skipped_empty += 1
            continue
        written_rows.append(normalized)
    return written_rows, skipped_empty


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def convert_input_to_jsonl(input_path: Path, output_path: Path, anonymize_author: bool = False) -> tuple[int, int]:
    records = load_records(input_path)
    rows, skipped_empty = convert_records(records, anonymize_author=anonymize_author)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_jsonl(output_path, rows)
    return len(rows), skipped_empty


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Convert google-reviews-scraper-pro export to reviews.jsonl")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--anonymize-author", action="store_true")
    return parser


def main() -> int:
    args = build_arg_parser().parse_args()
    written, skipped_empty = convert_input_to_jsonl(
        Path(args.input),
        Path(args.output),
        anonymize_author=args.anonymize_author,
    )
    print(f"written={written}")
    print(f"skipped_empty={skipped_empty}")
    print(f"output={Path(args.output)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
