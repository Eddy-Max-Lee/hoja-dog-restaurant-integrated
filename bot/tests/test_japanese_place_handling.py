"""Regression for the Yufuin 「ゆふいんベアーズ」 case (IG reel DgRCZi2JLeL)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from google_matcher import name_match_evidence, rank_candidates
from myHuggin import HugginManager


def test_kana_names_earn_character_coverage():
    evidence = name_match_evidence("ゆふいんベアーズ", "ゆふいんベアーズ 湯布院店")
    assert evidence["cjk_coverage"] == 1.0
    assert "high_cjk_coverage" in evidence["reason_codes"]


def test_hangul_names_earn_character_coverage():
    assert name_match_evidence("광장시장", "광장시장 먹자골목")["cjk_coverage"] == 1.0


def test_japanese_shop_outranks_unrelated_cafe_venue():
    ranked = rank_candidates(
        "ゆふいんベアーズ",
        "",
        [
            {"name": "湯布院花卉村", "types": ["cafe", "tourist_attraction"], "rating": 4.0},
            {"name": "ゆふいんベアーズ", "types": ["toy_store", "store"], "rating": 4.3},
        ],
    )
    assert ranked[0]["name"] == "ゆふいんベアーズ"


def test_place_gate_prompt_accepts_travel_shops_and_location_tags():
    prompt = HugginManager._build_food_relevance_prompt(
        HugginManager.__new__(HugginManager),
        "在由布院逛到一間拉拉熊專賣店🤍\n📍ゆふいんベアーズ",
        platform_name="IG",
        include_places=True,
    )
    assert "特色商店" in prompt
    assert "📍" in prompt
    assert "繁體中文理由" in prompt


def test_restaurant_only_gate_is_unchanged_for_food_flows():
    prompt = HugginManager._build_food_relevance_prompt(
        HugginManager.__new__(HugginManager), "內容", platform_name="IG", include_places=False
    )
    assert "特色商店" not in prompt


def test_candidate_extract_prompt_lists_shops_when_places_allowed():
    assert "特色商店" in HugginManager._candidate_extract_prompt(5, include_places=True)
    assert "特色商店" not in HugginManager._candidate_extract_prompt(5, include_places=False)
