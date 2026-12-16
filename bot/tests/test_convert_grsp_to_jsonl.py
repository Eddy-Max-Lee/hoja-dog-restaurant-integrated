import json
import sqlite3
from pathlib import Path

from scripts.convert_grsp_to_jsonl import convert_input_to_jsonl


def read_jsonl(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_json_list_dict_to_jsonl(tmp_path):
    input_path = tmp_path / "reviews.json"
    output_path = tmp_path / "reviews.jsonl"
    input_path.write_text(json.dumps([{"text": "好吃", "rating": 5, "review_id": "r1"}], ensure_ascii=False), encoding="utf-8")
    written, skipped = convert_input_to_jsonl(input_path, output_path)
    rows = read_jsonl(output_path)
    assert written == 1
    assert skipped == 0
    assert rows[0]["id"] == "r1"


def test_reviews_wrapper_to_jsonl(tmp_path):
    input_path = tmp_path / "reviews.json"
    output_path = tmp_path / "reviews.jsonl"
    input_path.write_text(json.dumps({"reviews": [{"text": "評論", "rating": 1}]}, ensure_ascii=False), encoding="utf-8")
    written, _ = convert_input_to_jsonl(input_path, output_path)
    rows = read_jsonl(output_path)
    assert written == 1
    assert len(rows[0]["id"]) == 16


def test_multilingual_description_prefers_zh_tw(tmp_path):
    input_path = tmp_path / "reviews.json"
    output_path = tmp_path / "reviews.jsonl"
    payload = [{"description": {"en": "english", "zh-TW": "繁中內容", "zh": "中文"}}]
    input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    convert_input_to_jsonl(input_path, output_path)
    rows = read_jsonl(output_path)
    assert rows[0]["text"] == "繁中內容"


def test_empty_text_is_skipped(tmp_path):
    input_path = tmp_path / "reviews.json"
    output_path = tmp_path / "reviews.jsonl"
    payload = [{"text": "   "}, {"text": "<b>有效評論</b>"}]
    input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    written, skipped = convert_input_to_jsonl(input_path, output_path)
    rows = read_jsonl(output_path)
    assert written == 1
    assert skipped == 1
    assert rows[0]["text"] == "有效評論"


def test_missing_id_generates_stable_16_char_id(tmp_path):
    input_path = tmp_path / "reviews.json"
    output_path = tmp_path / "reviews.jsonl"
    payload = [{"text": "同一則評論", "rating": 1, "time": "2024-01-01"}]
    input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    convert_input_to_jsonl(input_path, output_path)
    first = read_jsonl(output_path)[0]["id"]
    convert_input_to_jsonl(input_path, output_path)
    second = read_jsonl(output_path)[0]["id"]
    assert len(first) == 16
    assert first == second


def test_csv_to_jsonl(tmp_path):
    input_path = tmp_path / "reviews.csv"
    output_path = tmp_path / "reviews.jsonl"
    input_path.write_text("review_id,text,rating\nr2,評論內容,2\n", encoding="utf-8")
    written, _ = convert_input_to_jsonl(input_path, output_path)
    rows = read_jsonl(output_path)
    assert written == 1
    assert rows[0]["id"] == "r2"


def test_sqlite_reviews_table_to_jsonl(tmp_path):
    db_path = tmp_path / "reviews.db"
    output_path = tmp_path / "reviews.jsonl"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE reviews (review_id TEXT, comment TEXT, stars REAL, author TEXT)")
    conn.execute("INSERT INTO reviews VALUES (?, ?, ?, ?)", ("db1", "資料庫評論", 1, "作者"))
    conn.commit()
    conn.close()
    written, _ = convert_input_to_jsonl(db_path, output_path)
    rows = read_jsonl(output_path)
    assert written == 1
    assert rows[0]["text"] == "資料庫評論"


def test_anonymize_author_clears_author(tmp_path):
    input_path = tmp_path / "reviews.json"
    output_path = tmp_path / "reviews.jsonl"
    input_path.write_text(json.dumps([{"text": "評論", "author": "王小明"}], ensure_ascii=False), encoding="utf-8")
    convert_input_to_jsonl(input_path, output_path, anonymize_author=True)
    rows = read_jsonl(output_path)
    assert rows[0]["author"] == ""
