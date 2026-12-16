"""Field and audit policy for Google Place Details requests.

The field groups are deliberately explicit so changes to a request's cost
surface are easy to review.  This module contains no pricing or network
lookups; it only describes the approved request shape.
"""

BASE_DETAILS_FIELDS = (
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

SAME_REQUEST_SAME_SKU_FIELDS = (
    "priceLevel",
    "priceRange",
    "parkingOptions",
    "accessibilityOptions",
    "allowsDogs",
    "goodForChildren",
    "restroom",
)

SAME_REQUEST_SAME_SKU = "SAME_REQUEST_SAME_SKU"
HIGHER_SKU = "HIGHER_SKU"
EXTRA_API_CALL = "EXTRA_API_CALL"

AUDIT_POLICY_CLASSES = (
    SAME_REQUEST_SAME_SKU,
    HIGHER_SKU,
    EXTRA_API_CALL,
)
ALLOWED_POLICY_CLASSES = frozenset((SAME_REQUEST_SAME_SKU,))
DENIED_POLICY_CLASSES = frozenset((HIGHER_SKU, EXTRA_API_CALL))


def build_place_details_fields():
    """Return the ordered, duplicate-free Place Details field selection."""
    fields = []
    for field in BASE_DETAILS_FIELDS + SAME_REQUEST_SAME_SKU_FIELDS:
        if field not in fields:
            fields.append(field)
    return tuple(fields)


def build_place_details_field_mask():
    """Return the Place Details field mask for the approved field selection."""
    return ",".join(build_place_details_fields())


def is_policy_class_allowed(policy_class):
    """Return whether an audit policy class is allowed by default.

    Unknown classes are denied by default, keeping this pure policy metadata
    API fail-closed as new cost categories are introduced.
    """
    return policy_class in ALLOWED_POLICY_CLASSES


__all__ = [
    "BASE_DETAILS_FIELDS",
    "SAME_REQUEST_SAME_SKU_FIELDS",
    "SAME_REQUEST_SAME_SKU",
    "HIGHER_SKU",
    "EXTRA_API_CALL",
    "AUDIT_POLICY_CLASSES",
    "ALLOWED_POLICY_CLASSES",
    "DENIED_POLICY_CLASSES",
    "build_place_details_fields",
    "build_place_details_field_mask",
    "is_policy_class_allowed",
]
