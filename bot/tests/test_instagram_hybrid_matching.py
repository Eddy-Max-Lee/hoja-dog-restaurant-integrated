import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

import myGeo
import linet


class _FakeMapsClient:
    def geocode(self, *_args, **_kwargs):
        return [{"geometry": {"location": {"lat": 24.9825, "lng": 121.5415}}}]


def _place(place_id, name, address, lat=24.9825, lng=121.5415, rating=4.5, types=None):
    return {
        "id": place_id,
        "displayName": {"text": name},
        "formattedAddress": address,
        "location": {"latitude": lat, "longitude": lng},
        "rating": rating,
        "userRatingCount": 100,
        "types": types or ["restaurant"],
        "primaryType": (types or ["restaurant"])[0],
        "googleMapsUri": f"https://www.google.com/maps/place/?q=place_id:{place_id}",
        "reviews": [],
    }


def _manager(places):
    manager = myGeo.GeoManager.__new__(myGeo.GeoManager)
    manager._gmaps_client = _FakeMapsClient()
    manager.google_maps_api_key = "test-key"
    manager.google_maps_api_key_source = "test"
    manager._places_new_text_search = lambda *_args, **_kwargs: list(places)
    details = {row["id"]: row for row in places}
    manager._places_new_details = lambda place_id: dict(details[place_id])
    manager._fallback_with_amap = lambda result, *_args: result
    manager._fallback_geocode_nominatim = lambda *_args: None
    return manager


def _context():
    return {
        "url": "https://www.instagram.com/reel/DcdQbJICErW/",
        "author": "hoho_eatpatroller",
        "caption": "味譚韓式烤肉吃到飽，大坪林店",
        "shop_name": "味譚韓式烤肉吃到飽",
        "address": "新北市新店區大同里二十張路1巷2弄8號",
        "dishes": "牛肋條、豬肋排",
        "line_user_id": "line-user",
    }


def test_incident_core_name_selects_dapinglin_candidate_without_arbitration(monkeypatch):
    place = _place(
        "dapinglin",
        "味譚韓式烤肉吃到飽_大坪林店 KOREAN BBQ BUFFET RESTAURANT",
        "新北市新店區二十張路1巷2弄8號",
    )
    calls = []
    monkeypatch.setenv("GOOGLE_MATCH_LLM_MODE", "active")
    monkeypatch.setattr(
        myGeo.HugginManager,
        "arbitrate_google_candidates",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    result = _manager([place]).enrich_restaurant_with_google(
        "味譚韓式烤肉吃到飽",
        "新北市新店區大同里二十張路1巷2弄8號",
        attach_super_bad=False,
        match_context=_context(),
    )

    assert result["_selected_place_id"] == "dapinglin"
    assert result["_google_match_status"] == "selected"
    assert result["_match_source"] == "deterministic_single_candidate"
    assert calls == []


def test_low_close_candidates_use_llm_selected_candidate(monkeypatch):
    places = [
        _place("p1", "候選甲", "台北市測試路1號"),
        _place("p2", "候選乙", "台北市測試路1號", lat=24.9826),
    ]
    monkeypatch.setenv("GOOGLE_MATCH_LLM_MODE", "active")
    monkeypatch.setattr(
        myGeo.HugginManager,
        "arbitrate_google_candidates",
        lambda *_args, **_kwargs: {
            "decision": "candidate",
            "candidate_id": "C2",
            "confidence": 0.81,
            "reason_codes": ["renamed_store"],
            "reason": "第二家較可能是改名店家",
        },
    )

    result = _manager(places).enrich_restaurant_with_google(
        "完全不同的新店名",
        "台北市測試路1號",
        attach_super_bad=False,
        match_context=_context(),
    )

    assert result["_selected_place_id"] == "p2"
    assert result["_match_source"] == "llm_candidate"
    assert result["_match_confidence"] == 0.81


def test_llm_none_returns_source_only_search_link(monkeypatch):
    places = [_place("p1", "候選甲", "台北市測試路1號"), _place("p2", "候選乙", "台北市測試路1號")]
    monkeypatch.setenv("GOOGLE_MATCH_LLM_MODE", "active")
    monkeypatch.setattr(
        myGeo.HugginManager,
        "arbitrate_google_candidates",
        lambda *_args, **_kwargs: {
            "decision": "none",
            "candidate_id": None,
            "confidence": 0.9,
            "reason_codes": ["all_candidates_conflict"],
            "reason": "都不是",
        },
    )

    result = _manager(places).enrich_restaurant_with_google(
        "完全不同的新店名",
        "台北市測試路1號",
        attach_super_bad=False,
        match_context=_context(),
    )

    assert result["_google_match_status"] == "llm_rejected_all"
    assert result["rating"] == "不知道"
    assert result["gmap_link"].startswith("https://www.google.com/maps/search/?api=1&query=")


def test_llm_timeout_does_not_force_an_unverified_top_candidate(monkeypatch):
    places = [_place("p1", "候選甲", "台北市測試路1號"), _place("p2", "候選乙", "台北市測試路1號")]
    monkeypatch.setenv("GOOGLE_MATCH_LLM_MODE", "active")

    def timeout(*_args, **_kwargs):
        raise TimeoutError("arbitration timed out")

    monkeypatch.setattr(myGeo.HugginManager, "arbitrate_google_candidates", timeout)
    result = _manager(places).enrich_restaurant_with_google(
        "完全不同的新店名",
        "台北市測試路1號",
        attach_super_bad=False,
        match_context=_context(),
    )
    assert not result.get("_selected_place_id")
    assert result["_google_match_status"] == "ambiguous_candidates"


def test_no_candidates_returns_source_only_search_link(monkeypatch):
    monkeypatch.setenv("GOOGLE_MATCH_LLM_MODE", "active")
    result = _manager([]).enrich_restaurant_with_google(
        "只有IG店名",
        "台北市測試路1號",
        attach_super_bad=False,
        match_context=_context(),
    )
    assert result["_google_match_status"] == "no_candidates"
    assert result["gmap_link"].startswith("https://www.google.com/maps/search/?api=1&query=")


def test_llm_rejected_all_renders_note_and_persists_match_metadata():
    data = {
        "店家名稱": "IG 原文餐廳",
        "店家地址": "台北市測試路1號",
        "評語": "原文說很好吃",
        "推薦餐點": "牛肉麵",
        "Google星等": "不知道",
        "ai_labels": ["🍜 麵食"],
    }
    google_meta = {
        "_google_match_status": "llm_rejected_all",
        "_match_source": "llm_none",
        "_match_confidence": 0.0,
        "_match_scores": [{"candidate_id": "C1", "score": 0.3}],
        "_match_reason_codes": ["all_candidates_conflict"],
        "_arbitration": {"decision": "none"},
    }
    data["google_match_status"] = google_meta["_google_match_status"]

    linet._attach_detail_fields(data, google_meta)
    text = linet._build_restaurant_copy_text(data)

    assert "Hoja眼殘～Google地圖沒看到這家耶" in text
    assert data["Google星等"] == "不知道"
    assert data["detail_json"]["google_match"]["status"] == "llm_rejected_all"
    assert data["detail_json"]["google_match"]["arbitration"] == {"decision": "none"}


def test_yufuin_bears_remains_a_candidate_and_is_verified_against_original_caption(monkeypatch):
    places=[_place('bears','ゆふいんベアーズ','1524-1 Yufuin',types=['toy_store','store']),
            _place('village','湯布院花卉村','1503-3 Yufuin',types=['tourist_attraction','cafe','food'])]
    seen=[]
    monkeypatch.setenv('GOOGLE_MATCH_LLM_MODE','active')
    def arbitrate(_self,payload,**kw):
        seen.append(payload)
        candidate=next(c for c in payload['candidates'] if c['place_id']=='bears')
        return {'decision':'candidate','candidate_id':candidate['candidate_id'],'confidence':0.95}
    monkeypatch.setattr(myGeo.HugginManager,'arbitrate_google_candidates',arbitrate)
    result=_manager(places).enrich_restaurant_with_google('在由布院逛到一間拉拉熊專賣店🤍','',attach_super_bad=False,
             match_context={'caption':'在由布院逛到一間拉拉熊專賣店🤍'})
    assert result['_selected_place_id']=='bears'
    assert result['shop_name']=='ゆふいんベアーズ'
    assert seen[0]['instagram']['caption']=='在由布院逛到一間拉拉熊專賣店🤍'


def test_low_confidence_arbitration_does_not_authorize_an_unrelated_store(monkeypatch):
    places=[_place('p1','候選甲','台北市1號'),_place('p2','候選乙','台北市1號')]
    monkeypatch.setenv('GOOGLE_MATCH_LLM_MODE','active')
    monkeypatch.setattr(myGeo.HugginManager,'arbitrate_google_candidates',lambda *a,**kw:{'decision':'candidate','candidate_id':'C1','confidence':0.2})
    result=_manager(places).enrich_restaurant_with_google('完全不同的新店名','',attach_super_bad=False,match_context=_context())
    assert not result.get('_selected_place_id')
    assert result['_google_match_status']=='ambiguous_candidates'


def test_ambiguous_google_result_does_not_force_an_amap_fallback(monkeypatch):
    from unittest.mock import Mock
    manager=_manager([_place('p1','陌生商店','未知地址')])
    fallback=Mock(side_effect=AssertionError('ambiguous matches must remain source only'))
    manager._fallback_with_amap=fallback
    monkeypatch.setenv('GOOGLE_MATCH_LLM_MODE','off')
    result=manager.enrich_restaurant_with_google('完全不同名稱','',attach_super_bad=False)
    assert result['_google_match_status']=='ambiguous_candidates'
    fallback.assert_not_called()
