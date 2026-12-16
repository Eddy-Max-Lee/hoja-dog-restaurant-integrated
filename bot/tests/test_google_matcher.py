import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from google_matcher import (
    choose_candidate_pool,
    name_match_evidence,
    normalize_name,
    rank_candidates,
    route_ranked_candidates,
)


def _candidate(name, address, types, distance=0.8, rating=4.0, **extra):
    return {
        "name": name,
        "formatted_address": address,
        "types": types,
        "distance_score": distance,
        "rating": rating,
        **extra,
    }


def test_name_normalization_handles_width_punctuation_and_taiwan_variant():
    assert normalize_name(" 臺北・燒肉（大坪林店） ") == normalize_name("台北燒肉 大坪林店")


def test_core_chinese_name_containment_beats_whole_string_ratio():
    evidence = name_match_evidence(
        "味譚韓式烤肉吃到飽",
        "味譚韓式烤肉吃到飽_大坪林店 KOREAN BBQ BUFFET RESTAURANT",
    )
    assert evidence["score"] >= 0.95
    assert "core_name_contained" in evidence["reason_codes"]


def test_unrelated_names_remain_low():
    evidence = name_match_evidence("味譚韓式烤肉吃到飽", "捷運大坪林站")
    assert evidence["score"] < 0.4


def test_candidate_pool_keeps_food_and_nonfood_destinations():
    food = _candidate("市政府員工餐廳", "台北市1號", ["restaurant"])
    city_hall = _candidate("測試市政府", "台北市1號", ["local_government_office"])
    assert choose_candidate_pool([city_hall, food]) == [city_hall, food]
    assert choose_candidate_pool([city_hall]) == [city_hall]


def test_stops_named_after_a_landmark_never_outrank_the_landmark():
    # 2026-10-29 reel: "國立傳統藝術中心" bus stop scored above the museum itself.
    stop = _candidate("國立傳統藝術中心", "268宜蘭縣五結鄉", ["bus_stop", "transit_stop", "transit_station"])
    museum = _candidate("宜蘭國立傳統藝術中心", "268宜蘭縣五結鄉五濱路二段201號", ["museum"])

    assert choose_candidate_pool([stop, museum]) == [museum]
    assert choose_candidate_pool([stop]) == [stop]
    assert rank_candidates("傳統藝術中心", "", [stop, museum])[0]["name"] == "宜蘭國立傳統藝術中心"


def test_rank_keeps_same_address_different_name_and_selects_best_relative_score():
    ranked = rank_candidates(
        "新店名",
        "台北市測試路1號",
        [
            _candidate("舊店名", "台北市測試路1號", ["restaurant"], address_score=1.0, house_number_score=1.0),
            _candidate("別家店", "台北市測試路9號", ["restaurant"], distance=0.3, address_score=0.4),
        ],
    )
    assert len(ranked) == 2
    assert ranked[0]["name"] == "舊店名"


def test_low_absolute_score_with_clear_margin_needs_verification():
    ranked = [{"candidate_id": "C1", "score": 0.31}, {"candidate_id": "C2", "score": 0.10}]
    route = route_ranked_candidates(ranked, high_threshold=0.72, clear_margin=0.18)
    assert route == {"action": "arbitrate", "reason": "low_absolute_score"}


def test_low_close_candidates_request_arbitration():
    ranked = [{"candidate_id": "C1", "score": 0.40}, {"candidate_id": "C2", "score": 0.35}]
    route = route_ranked_candidates(ranked, high_threshold=0.72, clear_margin=0.18)
    assert route["action"] == "arbitrate"


def test_low_score_single_candidate_needs_verification():
    route = route_ranked_candidates([{"candidate_id": "C1", "score": 0.12}])
    assert route == {"action": "arbitrate", "reason": "low_absolute_score"}


def test_no_candidates_returns_source_only():
    assert route_ranked_candidates([]) == {"action": "source_only", "reason": "no_candidates"}


def test_japanese_store_names_survive_normalization():
    assert normalize_name('ゆふいんベアーズ') == 'ゆふいんベアーズ'
    assert name_match_evidence('ゆふいんベアーズ','ゆふいんベアーズ')['score'] == 1.0


def test_toy_store_is_not_dropped_because_a_nearby_attraction_has_a_cafe():
    store=_candidate('ゆふいんベアーズ','1524-1 Yufuin', ['toy_store','store'])
    attraction=_candidate('湯布院花卉村','1503-3 Yufuin',['tourist_attraction','cafe','food'])
    assert store in choose_candidate_pool([store,attraction])


def test_low_score_single_and_clear_margin_candidates_need_verification():
    assert route_ranked_candidates([{'candidate_id':'C1','score':0.2376}])['action']=='arbitrate'
    assert route_ranked_candidates([{'candidate_id':'C1','score':0.31},{'candidate_id':'C2','score':0.10}])['action']=='arbitrate'
