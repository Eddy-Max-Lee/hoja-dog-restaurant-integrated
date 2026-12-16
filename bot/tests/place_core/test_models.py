from dataclasses import FrozenInstanceError, fields as dataclass_fields, is_dataclass

import pytest

import hoja_place_core
from hoja_place_core import (
    DuplicateScope,
    ImportRequest,
    ImportResult,
    PlaceCandidate,
    PlaceType,
)


def test_package_exports_contract_and_version():
    assert hoja_place_core.__version__ == "1.0.0"
    assert set(hoja_place_core.__all__) == {
        "DuplicateScope",
        "ImportRequest",
        "ImportResult",
        "PlaceCandidate",
        "PlaceType",
        "PlaceImportBatch",
        "PlaceImportService",
    }


def test_place_type_values_are_declared_in_contract_order():
    assert list(PlaceType) == [
        PlaceType.RESTAURANT,
        PlaceType.ATTRACTION,
        PlaceType.HOTEL,
        PlaceType.UNKNOWN,
    ]
    assert [item.value for item in PlaceType] == [
        "restaurant",
        "attraction",
        "hotel",
        "unknown",
    ]


def test_duplicate_scope_values_match_contract():
    assert [item.value for item in DuplicateScope] == [
        "notebook_source",
        "notebook_place",
        "global_source",
        "global_place",
        "none",
    ]


def test_domain_models_are_frozen_dataclasses_with_expected_defaults():
    candidate = PlaceCandidate(display_name="Cafe")
    assert is_dataclass(candidate)
    assert candidate.place_type is PlaceType.UNKNOWN
    assert candidate.address == ""
    assert candidate.latitude is None
    assert candidate.longitude is None
    assert candidate.provider == ""
    assert candidate.provider_place_id == ""
    assert candidate.google_maps_url == ""
    assert candidate.fields == {}
    assert candidate.source_fields == {}
    assert candidate.private_fields == {}
    assert candidate.provider_cache_fields == {}
    assert candidate.provider_cache_ttl_seconds == 0

    request = ImportRequest(notebook_id="nb", actor_user_id="user", source_url="https://example.com")
    assert request.candidate is None
    assert request.requested_type is None

    result = ImportResult(
        place_id="place",
        notebook_id="nb",
        place_type=PlaceType.RESTAURANT,
        duplicate_scope=DuplicateScope.NONE,
        source_status="imported",
        api_calls_made=1,
        fields_updated=("display_name",),
    )
    assert result.fields_updated == ("display_name",)

    for instance in (candidate, request, result):
        with pytest.raises(FrozenInstanceError):
            setattr(instance, dataclass_fields(instance)[0].name, None)


@pytest.mark.parametrize(
    "scope",
    [DuplicateScope.NOTEBOOK_SOURCE, DuplicateScope.NOTEBOOK_PLACE],
)
def test_import_result_identifies_notebook_duplicates(scope):
    result = ImportResult("p", "n", PlaceType.UNKNOWN, scope, "duplicate", 0, ())
    assert result.is_notebook_duplicate is True
    assert result.is_global_reuse is False


@pytest.mark.parametrize("scope", [DuplicateScope.GLOBAL_SOURCE, DuplicateScope.GLOBAL_PLACE])
def test_import_result_identifies_global_reuse(scope):
    result = ImportResult("p", "n", PlaceType.UNKNOWN, scope, "reused", 0, ())
    assert result.is_notebook_duplicate is False
    assert result.is_global_reuse is True


def test_import_result_flags_are_false_for_no_duplicate():
    result = ImportResult("p", "n", PlaceType.UNKNOWN, DuplicateScope.NONE, "imported", 0, ())
    assert result.is_notebook_duplicate is False
    assert result.is_global_reuse is False
