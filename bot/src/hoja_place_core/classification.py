"""Provider type classification and confidence gates for places."""

from dataclasses import dataclass
from typing import Iterable

from .models import PlaceType


RESTAURANT_TYPES = {"restaurant", "cafe", "bakery", "bar", "meal_takeaway", "food"}
ATTRACTION_TYPES = {
    "tourist_attraction",
    "museum",
    "park",
    "zoo",
    "aquarium",
    "art_gallery",
    "amusement_park",
    "historical_landmark",
}
HOTEL_TYPES = {
    "hotel",
    "lodging",
    "motel",
    "resort_hotel",
    "bed_and_breakfast",
    "guest_house",
    "hostel",
}


@dataclass(frozen=True)
class Classification:
    """A provider-derived public place type and the evidence supporting it."""

    place_type: PlaceType
    confidence: float
    evidence: tuple[str, ...]

    @property
    def requires_confirmation(self) -> bool:
        return self.confidence < 0.80


def _normalise(value: object) -> str:
    return str(value or "").strip().lower()


def _category_for(value: str) -> PlaceType | None:
    if value in RESTAURANT_TYPES or value.endswith("_restaurant"):
        return PlaceType.RESTAURANT
    if value in ATTRACTION_TYPES:
        return PlaceType.ATTRACTION
    if value in HOTEL_TYPES:
        return PlaceType.HOTEL
    return None


def _unique(values: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return tuple(result)


def classify_provider_types(primary_type: str, types: list[str]) -> Classification:
    """Map Google/OSM-style types to one of the public place types.

    A recognized primary type wins over all secondary types. Without a primary
    match, one consistent secondary category is accepted; conflicting
    categories remain unknown and are sent through confirmation.
    """

    primary = _normalise(primary_type)
    secondary = _unique(_normalise(value) for value in (types or []))

    primary_category = _category_for(primary)
    if primary_category is not None:
        evidence = _unique(
            value for value in (primary, *secondary) if _category_for(value) is not None
        )
        return Classification(primary_category, 0.95, evidence)

    matched = tuple((value, category) for value in secondary if (category := _category_for(value)) is not None)
    categories = {category for _, category in matched}
    evidence = tuple(value for value, _ in matched)
    if len(categories) == 1:
        return Classification(next(iter(categories)), 0.85, evidence)
    if len(categories) > 1:
        return Classification(PlaceType.UNKNOWN, 0.50, evidence)
    return Classification(PlaceType.UNKNOWN, 0.0, ())
