"""Adapters for Recorder payloads used during normalized-place rollout."""

from copy import deepcopy
from typing import Any, Mapping

from .classification import classify_provider_types
from .models import PlaceCandidate, PlaceType
from .repository import GOOGLE_PROVIDER_CACHE_MAX_TTL_SECONDS


def _text(value: object) -> str:
    return str(value or "").strip()


def _optional_float(value: object) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _string_list(value: object) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        return [text for item in value if (text := _text(item))]
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return []


def _provider_place_id(data: Mapping[str, Any], detail_json: Mapping[str, Any]) -> str:
    direct = (
        data.get("_selected_place_id")
        or data.get("google_place_id")
        or data.get("place_id")
    )
    google_match = detail_json.get("google_match")
    if not direct and isinstance(google_match, Mapping):
        direct = google_match.get("selected_place_id")
    return _text(direct)


def _place_type(data: Mapping[str, Any], primary_type: str, types: list[str]) -> PlaceType:
    explicit = _text(data.get("place_type") or data.get("地點類型")).lower()
    try:
        if explicit:
            return PlaceType(explicit)
    except ValueError:
        pass
    return classify_provider_types(primary_type, types).place_type


def candidate_from_recorder_payload(data: Mapping[str, Any]) -> PlaceCandidate:
    """Translate the existing Chinese-key Recorder payload into shared data.

    The adapter is deliberately pure: it neither connects to PostgreSQL nor
    calls a provider. Existing detail data is retained as candidate fields so
    the normalized repository can persist it as canonical/source JSON.
    """
    if not isinstance(data, Mapping):
        raise TypeError("Recorder place payload must be a mapping")

    raw_detail = data.get("detail_json")
    detail_json = deepcopy(dict(raw_detail)) if isinstance(raw_detail, Mapping) else {}
    primary_type = _text(
        data.get("primary_type")
        or data.get("primaryType")
        or detail_json.get("primary_type")
        or detail_json.get("primaryType")
    )
    types = _string_list(
        data.get("types")
        or data.get("google_types")
        or detail_json.get("types")
        or detail_json.get("google_types")
    )
    google_maps_url = _text(data.get("gmap_link") or data.get("googleMapsUri"))
    provider_place_id = _provider_place_id(data, detail_json)

    source_trace = deepcopy(data.get("source_trace") or {})
    fields = {}
    provider_cache_fields = {
        "detail_json": detail_json,
        "google_types": types,
        "google_primary_type": primary_type,
        "google_rating": data.get("Google星等", data.get("google_rating")),
        "google_rating_count": data.get("google_rating_count"),
        "opening_hours_text": data.get("營業時間", data.get("opening_hours_text")),
        "opening_hours_raw": data.get("營業時間原始資料", data.get("opening_hours_raw")),
        "opening_hours_structured": data.get(
            "營業時間結構化資料", data.get("opening_hours_structured")
        ),
        "reservation_info": data.get("預約方式"),
        "booking_url": data.get("booking_url", data.get("訂位網站")),
        "google_review": data.get("Google評價", data.get("google_review")),
        "google_good_review": data.get(
            "google_good_review", data.get("Google好評總結")
        ),
        "google_bad_review": data.get(
            "google_bad_review", data.get("Google差評總結")
        ),
        "google_gemini_summary": data.get("google_gemini_summary"),
        "google_gemini_summary_source": data.get("google_gemini_summary_source"),
        "google_gemini_disclosure": data.get("google_gemini_disclosure"),
        "google_super_bad_review": data.get("google_super_bad_review"),
        "google_super_bad_reason": data.get("google_super_bad_reason"),
        "google_super_bad_category": data.get("google_super_bad_category"),
        "google_super_bad_score": data.get("google_super_bad_score"),
        "google_super_bad_count": data.get("google_super_bad_count"),
        "google_review_suspicion_score": data.get("google_review_suspicion_score"),
        "google_review_suspicion_level": data.get("google_review_suspicion_level"),
        "google_review_suspicion_reasons": data.get("google_review_suspicion_reasons"),
    }
    source_fields = {
        "source_author": data.get("貼文作者"),
        "recommended_dishes": data.get("推薦餐點"),
        "source_trace": source_trace,
    }
    promo_summary = data.get("promo_summary", data.get("優惠活動"))
    post_trace = source_trace.get("post") if isinstance(source_trace, Mapping) else None
    promo_is_social = isinstance(post_trace, Mapping) and bool(
        post_trace.get("has_promo_summary")
    )
    if promo_is_social and promo_summary not in (None, ""):
        source_fields["promo_summary"] = promo_summary

    private_fields = {}
    user_review = data.get("你的評價", data.get("user_review"))
    if user_review not in (None, ""):
        private_fields["user_review"] = user_review

    if not promo_is_social and promo_summary not in (None, ""):
        provider_cache_fields["promo_summary"] = promo_summary
    provider_cache_fields = {
        key: value
        for key, value in provider_cache_fields.items()
        if value not in (None, "", {}, [])
    }

    return PlaceCandidate(
        display_name=_text(data.get("店家名稱") or data.get("Google店家名稱")),
        place_type=_place_type(data, primary_type, types),
        address=_text(data.get("店家地址")),
        latitude=_optional_float(data.get("地圖經度")),
        longitude=_optional_float(data.get("地圖緯度")),
        provider="google_maps" if provider_place_id or google_maps_url else "",
        provider_place_id=provider_place_id,
        google_maps_url=google_maps_url,
        fields=fields,
        source_fields=source_fields,
        private_fields=private_fields,
        provider_cache_fields=provider_cache_fields,
        provider_cache_ttl_seconds=(
            GOOGLE_PROVIDER_CACHE_MAX_TTL_SECONDS if provider_cache_fields else 0
        ),
    )


__all__ = ["candidate_from_recorder_payload"]
