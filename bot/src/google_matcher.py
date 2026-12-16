from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher


FOOD_TYPES = {
    "restaurant",
    "cafe",
    "bakery",
    "bar",
    "meal_takeaway",
    "meal_delivery",
    "food",
}


def normalize_name(value) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower().replace("臺", "台")
    return "".join(char for char in text if char.isalnum())


def _cjk_chars(value):
    # Han ideographs plus Japanese kana and Korean Hangul, so names such as
    # 「ゆふいんベアーズ」 earn coverage instead of falling back to sequence only.
    return {
        char
        for char in value
        if "\u4e00" <= char <= "\u9fff" or "\u3040" <= char <= "\u30ff" or "\uac00" <= char <= "\ud7af"
    }


def name_match_evidence(source_name, candidate_name):
    source = normalize_name(source_name)
    candidate = normalize_name(candidate_name)
    if not source or not candidate:
        return {"score": 0.0, "reason_codes": ["missing_name"]}

    reasons = []
    exact = 1.0 if source == candidate else 0.0
    containment = 0.0
    shorter = min(source, candidate, key=len)
    if len(shorter) >= 4 and (source in candidate or candidate in source):
        containment = 0.97
        reasons.append("core_name_contained")

    source_chars = _cjk_chars(source)
    candidate_chars = _cjk_chars(candidate)
    coverage = len(source_chars & candidate_chars) / max(1, len(source_chars))
    sequence = SequenceMatcher(None, source, candidate).ratio()
    score = max(exact, containment, 0.75 * coverage + 0.25 * sequence)
    if exact:
        reasons.append("exact_normalized_name")
    if coverage >= 0.8:
        reasons.append("high_cjk_coverage")
    return {
        "score": round(min(1.0, score), 4),
        "exact": exact,
        "containment": containment,
        "cjk_coverage": round(coverage, 4),
        "sequence": round(sequence, 4),
        "reason_codes": reasons or ["sequence_only"],
    }


# Stops and car parks borrow a landmark's name but are never the place a post recommends.
NON_DESTINATION_TYPES = {
    "bus_stop",
    "bus_station",
    "transit_stop",
    "taxi_stand",
    "parking",
    "parking_lot",
}


def choose_candidate_pool(candidates):
    candidates = list(candidates or [])
    # A shop/hotel/attraction must not disappear because a nearby venue has a cafe.
    destinations = [row for row in candidates if not NON_DESTINATION_TYPES.intersection(set(row.get("types") or []))]
    return destinations or candidates


def _unit_float(value):
    try:
        return max(0.0, min(float(value or 0.0), 1.0))
    except (TypeError, ValueError):
        return 0.0


def rank_candidates(source_name, source_address, candidates):
    del source_address
    ranked = []
    for index, row in enumerate(choose_candidate_pool(candidates)[:5], start=1):
        item = dict(row)
        name = name_match_evidence(source_name, item.get("name"))
        address_score = _unit_float(item.get("address_score"))
        house_score = _unit_float(item.get("house_number_score"))
        distance_score = _unit_float(item.get("distance_score"))
        food_score = 1.0 if FOOD_TYPES.intersection(set(item.get("types") or [])) else 0.0
        try:
            rating_score = max(0.0, min(float(item.get("rating") or 0.0), 5.0)) / 5.0
        except (TypeError, ValueError):
            rating_score = 0.0
        total = (
            0.40 * name["score"]
            + 0.20 * address_score
            + 0.15 * house_score
            + 0.15 * distance_score
            + 0.08 * food_score
            + 0.02 * rating_score
        )
        item.update(
            {
                "candidate_id": f"C{index}",
                "score": round(total, 4),
                "name_evidence": name,
                "score_components": {
                    "name": name["score"],
                    "address": address_score,
                    "house_number": house_score,
                    "distance": distance_score,
                    "food_type": food_score,
                    "rating": rating_score,
                },
            }
        )
        ranked.append(item)
    return sorted(ranked, key=lambda row: (-row["score"], row["candidate_id"]))


def route_ranked_candidates(ranked, high_threshold=0.72, clear_margin=0.18):
    ranked = list(ranked or [])
    if not ranked:
        return {"action": "source_only", "reason": "no_candidates"}
    top = ranked[0]
    if float(top.get("score", 0.0)) < 0.45:
        return {"action": "arbitrate", "reason": "low_absolute_score"}
    evidence = top.get("name_evidence")
    if isinstance(evidence, dict) and float(evidence.get("score") or 0) < 0.45:
        return {"action": "arbitrate", "reason": "weak_name_evidence"}
    if len(ranked) == 1:
        return {"action": "select", "candidate_id": top["candidate_id"], "reason": "single_candidate"}
    if top["score"] >= high_threshold:
        return {"action": "select", "candidate_id": top["candidate_id"], "reason": "high_score"}
    if top["score"] - ranked[1]["score"] >= clear_margin:
        return {"action": "select", "candidate_id": top["candidate_id"], "reason": "clear_margin"}
    return {"action": "arbitrate", "reason": "low_close_scores"}
