from hoja_place_core.cost_policy import (
    BASE_DETAILS_FIELDS,
    SAME_REQUEST_SAME_SKU_FIELDS,
    SAME_REQUEST_SAME_SKU,
    HIGHER_SKU,
    EXTRA_API_CALL,
    build_place_details_fields,
    build_place_details_field_mask,
    is_policy_class_allowed,
)


EXPECTED_BASE_FIELDS = (
    "id",
    "displayName",
    "formattedAddress",
    "location",
    "rating",
    "userRatingCount",
    "types",
    "primaryType",
    "googleMapsUri",
    "reviews",
    "nationalPhoneNumber",
    "internationalPhoneNumber",
    "websiteUri",
    "regularOpeningHours",
    "currentOpeningHours",
    "utcOffsetMinutes",
    "generativeSummary",
    "reviewSummary",
)

EXPECTED_SAME_REQUEST_FIELDS = (
    "priceLevel",
    "priceRange",
    "parkingOptions",
    "accessibilityOptions",
    "allowsDogs",
    "goodForChildren",
    "restroom",
)


def test_base_details_fields_match_recorder_baseline():
    assert BASE_DETAILS_FIELDS == EXPECTED_BASE_FIELDS


def test_same_request_fields_are_all_included():
    assert SAME_REQUEST_SAME_SKU_FIELDS == EXPECTED_SAME_REQUEST_FIELDS
    assert set(EXPECTED_SAME_REQUEST_FIELDS).issubset(build_place_details_fields())


def test_field_builder_deduplicates_and_preserves_stable_order():
    fields = build_place_details_fields()

    assert fields == EXPECTED_BASE_FIELDS + EXPECTED_SAME_REQUEST_FIELDS
    assert len(fields) == len(set(fields))
    assert build_place_details_fields() == fields


def test_field_mask_is_exact_comma_joined_policy_order():
    assert build_place_details_field_mask() == ",".join(build_place_details_fields())
    assert " " not in build_place_details_field_mask()


def test_only_same_request_same_sku_is_allowed_by_default():
    assert is_policy_class_allowed(SAME_REQUEST_SAME_SKU) is True
    assert is_policy_class_allowed(HIGHER_SKU) is False
    assert is_policy_class_allowed(EXTRA_API_CALL) is False
    assert is_policy_class_allowed("UNRECOGNIZED_CATEGORY") is False
