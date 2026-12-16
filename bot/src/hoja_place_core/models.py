"""Shared place import domain models."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping


class PlaceType(str, Enum):
    RESTAURANT = "restaurant"
    ATTRACTION = "attraction"
    HOTEL = "hotel"
    UNKNOWN = "unknown"


class DuplicateScope(str, Enum):
    NOTEBOOK_SOURCE = "notebook_source"
    NOTEBOOK_PLACE = "notebook_place"
    GLOBAL_SOURCE = "global_source"
    GLOBAL_PLACE = "global_place"
    NONE = "none"


@dataclass(frozen=True)
class PlaceCandidate:
    display_name: str
    place_type: PlaceType = PlaceType.UNKNOWN
    address: str = ""
    latitude: float | None = None
    longitude: float | None = None
    provider: str = ""
    provider_place_id: str = ""
    google_maps_url: str = ""
    fields: Mapping[str, Any] = field(default_factory=dict)
    source_fields: Mapping[str, Any] = field(default_factory=dict)
    private_fields: Mapping[str, Any] = field(default_factory=dict)
    provider_cache_fields: Mapping[str, Any] = field(default_factory=dict)
    provider_cache_ttl_seconds: int = 0


@dataclass(frozen=True)
class ImportRequest:
    notebook_id: str
    actor_user_id: str
    source_url: str
    candidate: PlaceCandidate | None = None
    requested_type: PlaceType | None = None
    source_place_key: str = ""


@dataclass(frozen=True)
class ImportResult:
    place_id: str
    notebook_id: str
    place_type: PlaceType
    duplicate_scope: DuplicateScope
    source_status: str
    api_calls_made: int
    fields_updated: tuple[str, ...]

    @property
    def is_notebook_duplicate(self) -> bool:
        return self.duplicate_scope in {
            DuplicateScope.NOTEBOOK_SOURCE,
            DuplicateScope.NOTEBOOK_PLACE,
        }

    @property
    def is_global_reuse(self) -> bool:
        return self.duplicate_scope in {
            DuplicateScope.GLOBAL_SOURCE,
            DuplicateScope.GLOBAL_PLACE,
        }
