from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any


CATEGORY_ENUM = [
    "food_safety",
    "hygiene",
    "fraud_price",
    "severe_service",
    "safety_injury",
    "reservation_failure",
    "severe_quality_gap",
    "other",
    "none",
]

HIGH_RISK_KEYWORDS = {
    "food_safety": [
        "發霉", "臭酸", "變質", "過期", "不新鮮", "食物中毒", "拉肚子", "腹瀉", "嘔吐", "吐了", "吃壞",
    ],
    "hygiene": [
        "蟑螂", "老鼠", "蟲", "蒼蠅", "頭髮", "異物", "衛生", "很髒", "髒亂", "沒洗",
    ],
    "fraud_price": [
        "詐騙", "騙", "被坑", "坑錢", "亂收", "多收", "加價", "強迫", "服務費", "不退費", "退費", "菜單價格", "價格不符", "結帳", "發票",
    ],
    "severe_service": [
        "辱罵", "罵人", "嗆", "威脅", "歧視", "趕客人", "態度惡劣", "惡劣", "完全不處理", "不道歉", "不負責", "報警",
    ],
    "safety_injury": [
        "受傷", "燙傷", "跌倒", "滑倒", "割傷", "危險", "安全", "冒煙", "燒焦",
    ],
    "reservation_failure": [
        "訂位", "預約", "不認帳", "沒有紀錄", "等了一小時", "等1小時", "取消",
    ],
    "severe_quality_gap": [
        "完全不像", "照片不符", "貨不對板", "難以下嚥", "不能吃", "冷掉", "壞掉",
    ],
}

NEGATIVE_TONE_KEYWORDS = [
    "差", "爛", "糟", "失望", "不推", "不推薦", "不會再來", "拒絕往來", "踩雷", "雷店",
    "很貴", "難吃", "普通", "傻眼", "生氣", "噁心", "誇張", "離譜",
]

GENERIC_FIVE_STAR_PHRASES = [
    "餐點美味", "服務親切", "值得推薦", "環境舒適", "服務很好", "食物好吃",
    "下次再來", "推薦大家", "值得再訪", "非常棒", "用餐體驗", "再次光臨",
    "店家用心", "品質優良",
]

CONSUMPTION_DETAIL_TERMS = [
    "牛舌", "燉飯", "牛肉", "雞肉", "豬肉", "海鮮", "火鍋", "咖啡", "拉麵", "牛肉麵",
    "價格", "元", "$", "份量", "排隊", "候位", "分鐘", "小時", "座位", "靠窗", "二樓",
    "樓梯", "嬰兒車", "偏甜", "偏鹹", "偏辣", "口味", "烤網", "冷氣", "油煙", "菜單",
]


@dataclass
class ReviewRecord:
    id: str
    rating: float | None
    text: str
    author: str
    time: str
    source: str


@dataclass
class Classification:
    id: str
    super_bad: bool
    score: int
    category: str
    reason: str
    method: str


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def build_stable_id(text: str, rating: Any, time_value: Any) -> str:
    payload = f"{normalize_text(text)}|{rating}|{time_value}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def normalize_rating(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def build_cache_key(text: str, rating: Any) -> str:
    payload = f"{normalize_text(text).lower()}|{rating}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def find_high_risk_match(text: str) -> tuple[str | None, str | None]:
    normalized = normalize_text(text)
    for category, keywords in HIGH_RISK_KEYWORDS.items():
        for keyword in keywords:
            if keyword in normalized:
                return category, keyword
    return None, None


def has_negative_tone(text: str) -> bool:
    normalized = normalize_text(text)
    return any(keyword in normalized for keyword in NEGATIVE_TONE_KEYWORDS)


def parse_review_date(value: Any):
    text = str(value or "").strip()
    if not text:
        return None
    normalized = text.replace("/", "-")
    match = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", normalized)
    if match:
        try:
            return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3))).date()
        except ValueError:
            return None
    try:
        return datetime.fromisoformat(normalized.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def review_has_consumption_detail(text: str) -> bool:
    review = str(text or "")
    if any(term in review for term in CONSUMPTION_DETAIL_TERMS):
        return True
    return bool(re.search(r"\d+\s*(分鐘|小時|元|人|點|次)", review))


def is_generic_positive_review(text: str) -> bool:
    review = str(text or "").strip()
    if not review:
        return False
    phrase_hits = sum(1 for phrase in GENERIC_FIVE_STAR_PHRASES if phrase in review)
    return phrase_hits >= 2 and not review_has_consumption_detail(review)


def review_similarity_key(text: str) -> str:
    review = re.sub(r"[，。！？、,.!?\s]+", "", str(text or "").lower())
    for token in CONSUMPTION_DETAIL_TERMS:
        review = review.replace(token.lower(), "")
    return review[:24]


def review_suspicion_level(score: int) -> str:
    if score <= 2:
        return "沒有明顯異常"
    if score <= 4:
        return "輕度疑慮"
    if score <= 6:
        return "值得深入查"
    return "高度異常，但不直接斷言造假"


def calculate_review_suspicion(reviews: list[ReviewRecord]) -> dict[str, Any]:
    five_star_rows = [review for review in reviews if normalize_rating(review.rating) is not None and float(review.rating) >= 4.5]
    score = 0
    reasons: list[str] = []

    by_day: dict[Any, int] = {}
    for review in five_star_rows:
        day = parse_review_date(review.time)
        if day:
            by_day[day] = by_day.get(day, 0) + 1
    if by_day:
        max_daily = max(by_day.values())
        window_max = 0
        for day in by_day:
            window_total = sum(by_day.get(day + timedelta(days=offset), 0) for offset in range(3))
            window_max = max(window_max, window_total)
        if max_daily >= 15 or window_max >= 30:
            score += 2
            reasons.append("短時間出現大量五星評論")

    if len(five_star_rows) >= 5:
        generic_count = sum(1 for review in five_star_rows if is_generic_positive_review(review.text))
        if generic_count / len(five_star_rows) >= 0.6:
            score += 1
            reasons.append("大量五星內容偏空泛")

        no_detail_count = sum(1 for review in five_star_rows if not review_has_consumption_detail(review.text))
        if no_detail_count / len(five_star_rows) >= 0.7:
            score += 1
            reasons.append("大量五星缺少菜名、價格、排隊時間等消費細節")

        similarity_counts: dict[str, int] = {}
        for review in five_star_rows:
            key = review_similarity_key(review.text)
            if key:
                similarity_counts[key] = similarity_counts.get(key, 0) + 1
        if similarity_counts and max(similarity_counts.values()) >= 3:
            score += 1
            reasons.append("多則五星句型或用詞高度雷同")

    detail_rows = [review for review in reviews if review_has_consumption_detail(review.text)]
    if len(reviews) >= 5 and len(detail_rows) / len(reviews) >= 0.5:
        score -= 1
        reasons.append("評論包含較多具體菜色或消費經驗，疑慮下修")

    score = max(0, min(10, score))
    return {
        "score": score,
        "level": review_suspicion_level(score),
        "reasons": reasons,
    }


def is_ai_candidate(review: ReviewRecord) -> tuple[bool, str]:
    text = normalize_text(review.text)
    if not text:
        return False, "empty_text"

    category, keyword = find_high_risk_match(text)
    if review.rating is not None and review.rating >= 4 and not keyword:
        return False, "high_rating_without_risk"
    if len(text) < 8 and not keyword:
        return False, "too_short_without_risk"
    if keyword:
        return True, f"high_risk_keyword:{category}:{keyword}"
    if review.rating is not None and review.rating <= 2 and len(text) >= 15:
        return True, "low_rating_long_text"
    if review.rating is not None and review.rating <= 3 and has_negative_tone(text):
        return True, "negative_tone"
    return False, "not_candidate"


def conservative_fallback(review_id: str, method: str = "fallback") -> Classification:
    return Classification(
        id=review_id,
        super_bad=False,
        score=5,
        category="other",
        reason="模型漏判，保守處理",
        method=method,
    )


def rule_only_classification(review: ReviewRecord, candidate_reason: str) -> Classification:
    category, keyword = find_high_risk_match(review.text)
    if category and keyword:
        return Classification(
            id=review.id,
            super_bad=True,
            score=8,
            category=category,
            reason=f"規則命中高風險關鍵字：{keyword}",
            method="rule",
        )
    if candidate_reason == "empty_text":
        return Classification(review.id, False, 0, "none", "空評論，略過", "rule")
    return Classification(review.id, False, 3, "none", "規則判定非超級差評", "rule")


def load_reviews(path: Path) -> tuple[list[ReviewRecord], int]:
    reviews: list[ReviewRecord] = []
    skipped_empty = 0
    with path.open("r", encoding="utf-8") as fh:
        for line_no, raw_line in enumerate(fh, start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as err:
                raise ValueError(f"invalid JSONL at line {line_no}: {err}") from err
            text = normalize_text(payload.get("text", ""))
            rating = normalize_rating(payload.get("rating"))
            time_value = str(payload.get("time", "") or "").strip()
            review_id = str(payload.get("id") or "").strip() or build_stable_id(text, rating, time_value)
            if not text:
                skipped_empty += 1
            reviews.append(
                ReviewRecord(
                    id=review_id,
                    rating=rating,
                    text=text,
                    author=str(payload.get("author", "") or "").strip(),
                    time=time_value,
                    source=str(payload.get("source", "") or "").strip(),
                )
            )
    return reviews, skipped_empty


def load_cache(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise ValueError(f"cache file is not valid JSON: {path}") from err
    return payload if isinstance(payload, dict) else {}


def save_cache(path: Path, cache: dict[str, dict[str, Any]]) -> None:
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


def build_output_schema() -> dict[str, Any]:
    return {
        "type": "array",
        "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["id", "super_bad", "score", "category", "reason"],
            "properties": {
                "id": {"type": "string"},
                "super_bad": {"type": "boolean"},
                "score": {"type": "integer", "minimum": 0, "maximum": 10},
                "category": {"type": "string", "enum": CATEGORY_ENUM},
                "reason": {"type": "string"},
            },
        },
    }


def build_prompt(batch: list[ReviewRecord], max_text_chars: int) -> str:
    rows = []
    for review in batch:
        rows.append(
            {
                "id": review.id,
                "rating": review.rating,
                "text": normalize_text(review.text)[:max_text_chars],
            }
        )
    payload = json.dumps(rows, ensure_ascii=False, indent=2)
    return (
        "你是餐廳評論風險分類器。請依照輸入評論判斷是否屬於「超級差評」。\n"
        "定義：超級差評 = 具體負面事件 + 高消費風險 + 明顯影響消費決策。\n"
        "高風險重點：食安、衛生、金錢或詐欺爭議、嚴重服務失當、安全風險、預約重大失信、重大品質落差。\n"
        "一般負評如不好吃、偏貴、普通、等很久，若沒有具體高風險事件，通常不算超級差評。\n"
        "請只輸出 JSON 陣列，不要 markdown，不要額外說明。\n"
        "每則評論都必須輸出欄位：id, super_bad, score, category, reason。\n"
        "reason 必須使用繁體中文。\n"
        "category 只能是：food_safety, hygiene, fraud_price, severe_service, safety_injury, reservation_failure, severe_quality_gap, other, none。\n"
        "score 規則：0-3 表示普通評論或輕微負評；4-6 表示一般差評但風險不足；7-10 表示超級差評。\n"
        "以下是要判斷的評論 JSON：\n"
        f"{payload}\n"
    )


def extract_first_json_array(raw_text: str) -> list[dict[str, Any]] | None:
    text = str(raw_text or "")
    for start in [m.start() for m in re.finditer(r"\[", text)]:
        depth = 0
        for index in range(start, len(text)):
            char = text[index]
            if char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    chunk = text[start:index + 1]
                    try:
                        payload = json.loads(chunk)
                    except json.JSONDecodeError:
                        break
                    if isinstance(payload, list):
                        return payload
                    break
    return None


def parse_model_output(text: str) -> list[dict[str, Any]]:
    try:
        payload = json.loads(text)
        if isinstance(payload, list):
            return payload
    except json.JSONDecodeError:
        pass
    extracted = extract_first_json_array(text)
    if extracted is None:
        raise ValueError("Codex output is not valid JSON array")
    return extracted


def save_debug(debug_dir: Path | None, name: str, content: str) -> None:
    if not debug_dir:
        return
    debug_dir.mkdir(parents=True, exist_ok=True)
    (debug_dir / name).write_text(content, encoding="utf-8")


def run_codex_batch(
    batch: list[ReviewRecord],
    codex_bin: str,
    codex_model: str | None,
    max_text_chars: int,
    debug_dir: Path | None,
    batch_index: int,
) -> list[dict[str, Any]]:
    prompt = build_prompt(batch, max_text_chars)
    with tempfile.TemporaryDirectory(prefix="bad_super_") as temp_dir:
        temp_path = Path(temp_dir)
        output_path = temp_path / "codex_output.json"
        schema_path = temp_path / "schema.json"
        schema_path.write_text(json.dumps(build_output_schema(), ensure_ascii=False, indent=2), encoding="utf-8")
        cmd = [
            codex_bin,
            "exec",
            "--color", "never",
            "--sandbox", "read-only",
            "--skip-git-repo-check",
            "--output-last-message", str(output_path),
            "--output-schema", str(schema_path),
        ]
        if codex_model:
            cmd.extend(["--model", codex_model])
        cmd.append("-")

        result = subprocess.run(
            cmd,
            input=prompt,
            text=True,
            capture_output=True,
            check=False,
        )
        stdout = result.stdout or ""
        stderr = result.stderr or ""
        save_debug(debug_dir, f"batch_{batch_index:03d}_prompt.txt", prompt)
        save_debug(debug_dir, f"batch_{batch_index:03d}_stdout.txt", stdout)
        save_debug(debug_dir, f"batch_{batch_index:03d}_stderr.txt", stderr)

        output_text = output_path.read_text(encoding="utf-8") if output_path.exists() else stdout
        if result.returncode != 0:
            raise RuntimeError(
                "Codex exec failed.\n"
                f"stdout(last2000)=\n{stdout[-2000:]}\n"
                f"stderr(last2000)=\n{stderr[-2000:]}"
            )
        try:
            return parse_model_output(output_text)
        except ValueError:
            combined = "\n".join([output_text, stdout, stderr])
            return parse_model_output(combined)


def coerce_classification(raw: dict[str, Any], review_id: str, method: str) -> Classification:
    category = str(raw.get("category") or "other").strip()
    if category not in CATEGORY_ENUM:
        category = "other"
    try:
        score = int(raw.get("score"))
    except (TypeError, ValueError):
        score = 5
    score = max(0, min(10, score))
    reason = str(raw.get("reason") or "").strip() or "模型漏判，保守處理"
    return Classification(
        id=str(raw.get("id") or review_id),
        super_bad=bool(raw.get("super_bad")),
        score=score,
        category=category,
        reason=reason,
        method=method,
    )


def classify_reviews(args: argparse.Namespace) -> dict[str, Any]:
    reviews, skipped_empty = load_reviews(Path(args.reviews_jsonl))
    output_dir = Path(args.output_dir)
    cache_path = Path(args.cache_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    debug_dir = Path(args.debug_dir) if args.debug_dir else None

    cache = load_cache(cache_path)
    classifications: dict[str, Classification] = {}
    ai_candidates: list[ReviewRecord] = []
    candidate_reasons: dict[str, str] = {}

    for review in reviews:
        should_send, reason = is_ai_candidate(review)
        candidate_reasons[review.id] = reason
        if not review.text:
            classifications[review.id] = rule_only_classification(review, reason)
            continue
        if args.no_ai:
            classifications[review.id] = rule_only_classification(review, reason)
            continue
        if not should_send:
            classifications[review.id] = rule_only_classification(review, reason)
            continue
        cache_key = build_cache_key(review.text, review.rating)
        cached = cache.get(cache_key)
        if isinstance(cached, dict):
            cached_payload = dict(cached)
            cached_payload["method"] = "cache"
            classifications[review.id] = coerce_classification(cached_payload, review.id, "cache")
            continue
        ai_candidates.append(review)

    if args.dry_run:
        preview = [
            {
                "id": review.id,
                "rating": review.rating,
                "reason": candidate_reasons.get(review.id, ""),
                "text": review.text[:80],
            }
            for review in ai_candidates[:10]
        ]
        return {
            "dry_run": True,
            "total_reviews": len(reviews),
            "skipped_empty": skipped_empty,
            "would_send_to_ai": len(ai_candidates),
            "preview": preview,
        }

    if not args.no_ai:
        for batch_index, start in enumerate(range(0, len(ai_candidates), args.batch_size), start=1):
            batch = ai_candidates[start:start + args.batch_size]
            raw_results = run_codex_batch(
                batch=batch,
                codex_bin=args.codex_bin,
                codex_model=args.codex_model,
                max_text_chars=args.max_text_chars,
                debug_dir=debug_dir,
                batch_index=batch_index,
            )
            by_id = {
                str(item.get("id") or ""): coerce_classification(item, str(item.get("id") or ""), "codex")
                for item in raw_results if isinstance(item, dict)
            }
            for review in batch:
                result = by_id.get(review.id) or conservative_fallback(review.id, "codex")
                classifications[review.id] = result
                cache[build_cache_key(review.text, review.rating)] = {
                    "id": review.id,
                    "super_bad": result.super_bad,
                    "score": result.score,
                    "category": result.category,
                    "reason": result.reason,
                    "method": "codex",
                }
        save_cache(cache_path, cache)

    rows = []
    super_bad_count = 0
    for review in reviews:
        result = classifications.get(review.id) or conservative_fallback(review.id)
        if result.super_bad:
            super_bad_count += 1
        rows.append(
            {
                "id": review.id,
                "rating": review.rating,
                "text": review.text,
                "author": review.author,
                "time": review.time,
                "source": review.source,
                "super_bad": result.super_bad,
                "score": result.score,
                "category": result.category,
                "reason": result.reason,
                "method": result.method,
            }
        )

    suspicion = calculate_review_suspicion(reviews)
    summary = {
        "total_reviews": len(reviews),
        "skipped_empty": skipped_empty,
        "ai_candidates": len(ai_candidates),
        "super_bad_count": super_bad_count,
        "review_suspicion_score": suspicion["score"],
        "review_suspicion_level": suspicion["level"],
        "review_suspicion_reasons": suspicion["reasons"],
    }
    return {"summary": summary, "rows": rows}


def write_outputs(output_dir: Path, payload: dict[str, Any]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "summary.json").write_text(
        json.dumps(payload.get("summary", {}), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    with (output_dir / "results.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["id", "rating", "text", "author", "time", "source", "super_bad", "score", "category", "reason", "method"],
        )
        writer.writeheader()
        for row in payload.get("rows", []):
            writer.writerow(row)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Classify super bad restaurant reviews from reviews.jsonl")
    parser.add_argument("--reviews-jsonl", required=True)
    parser.add_argument("--output-dir", default="./bad_super_output")
    parser.add_argument("--cache-path", default="./bad_super_cache.json")
    parser.add_argument("--batch-size", type=int, default=25)
    parser.add_argument("--max-text-chars", type=int, default=600)
    parser.add_argument("--codex-bin", default="codex")
    parser.add_argument("--codex-model")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-ai", action="store_true")
    parser.add_argument("--debug-dir")
    return parser


def main() -> int:
    parser = build_arg_parser()
    args = parser.parse_args()
    result = classify_reviews(args)
    if result.get("dry_run"):
        print(f"total_reviews={result['total_reviews']}")
        print(f"skipped_empty={result['skipped_empty']}")
        print(f"would_send_to_ai={result['would_send_to_ai']}")
        print("ai_candidates_preview=" + json.dumps(result["preview"], ensure_ascii=False))
        return 0

    output_dir = Path(args.output_dir)
    write_outputs(output_dir, result)
    print(f"results_json={output_dir / 'results.json'}")
    print(f"results_csv={output_dir / 'results.csv'}")
    print(f"summary_json={output_dir / 'summary.json'}")
    print(f"super_bad_count={result['summary']['super_bad_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
