from dataclasses import FrozenInstanceError

import pytest

from hoja_place_core.classification import Classification, classify_provider_types
from hoja_place_core.models import PlaceType


@pytest.mark.parametrize(
    ("primary_type", "types", "expected"),
    [
        ("restaurant", ["food"], PlaceType.RESTAURANT),
        ("museum", ["tourist_attraction"], PlaceType.ATTRACTION),
        ("hotel", ["lodging"], PlaceType.HOTEL),
    ],
)
def test_provider_types_map_to_public_place_types(primary_type, types, expected):
    assert classify_provider_types(primary_type, types).place_type is expected


def test_unknown_type_has_no_evidence_and_requires_confirmation():
    result = classify_provider_types("establishment", [])

    assert result == Classification(PlaceType.UNKNOWN, 0.0, ())
    assert result.requires_confirmation is True


def test_primary_type_takes_priority_over_conflicting_secondary_types():
    result = classify_provider_types("hotel", ["museum", "lodging"])

    assert result.place_type is PlaceType.HOTEL
    assert result.confidence == 0.95
    assert result.evidence[0] == "hotel"


def test_secondary_types_classify_when_primary_is_unrecognized():
    result = classify_provider_types("establishment", ["  CAFE  "])

    assert result.place_type is PlaceType.RESTAURANT
    assert result.confidence == 0.85
    assert result.evidence == ("cafe",)


def test_conflicting_secondary_categories_are_unknown_with_all_evidence():
    result = classify_provider_types("establishment", ["museum", "restaurant", "hotel"])

    assert result.place_type is PlaceType.UNKNOWN
    assert result.confidence == 0.50
    assert result.evidence == ("museum", "restaurant", "hotel")
    assert result.requires_confirmation is True


@pytest.mark.parametrize(
    "provider_type",
    [
        "restaurant",
        "cafe",
        "bakery",
        "bar",
        "meal_takeaway",
        "food",
        "pizza_restaurant",
    ],
)
def test_restaurant_provider_types_include_suffix_variants(provider_type):
    assert classify_provider_types(provider_type, []).place_type is PlaceType.RESTAURANT


@pytest.mark.parametrize(
    "provider_type",
    [
        "tourist_attraction",
        "museum",
        "park",
        "zoo",
        "aquarium",
        "art_gallery",
        "amusement_park",
        "historical_landmark",
    ],
)
def test_attraction_provider_types_are_supported(provider_type):
    assert classify_provider_types(provider_type, []).place_type is PlaceType.ATTRACTION


@pytest.mark.parametrize(
    "provider_type",
    ["hotel", "lodging", "motel", "resort_hotel", "bed_and_breakfast", "guest_house", "hostel"],
)
def test_hotel_provider_types_are_supported(provider_type):
    assert classify_provider_types(provider_type, []).place_type is PlaceType.HOTEL


def test_type_values_are_stripped_lowercased_and_blank_values_ignored():
    result = classify_provider_types("  MuSeUm ", ["", "  ", "TOURIST_ATTRACTION"])

    assert result.place_type is PlaceType.ATTRACTION
    assert result.confidence == 0.95
    assert result.evidence[0] == "museum"
    assert "" not in result.evidence


def test_classification_is_frozen():
    result = Classification(PlaceType.RESTAURANT, 0.85, ("cafe",))

    with pytest.raises(FrozenInstanceError):
        result.confidence = 0.95


@pytest.mark.parametrize("confidence, expected", [(0.79, True), (0.80, False), (0.81, False)])
def test_confirmation_gate_is_inclusive_at_eighty_percent(confidence, expected):
    assert Classification(PlaceType.RESTAURANT, confidence, ()).requires_confirmation is expected
