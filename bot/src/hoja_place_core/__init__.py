"""Public API for the shared place import domain contract."""

from .models import DuplicateScope, ImportRequest, ImportResult, PlaceCandidate, PlaceType
from .service import PlaceImportBatch, PlaceImportService

__version__ = "1.0.0"

__all__ = [
    "DuplicateScope",
    "ImportRequest",
    "ImportResult",
    "PlaceCandidate",
    "PlaceType",
    "PlaceImportBatch",
    "PlaceImportService",
]
