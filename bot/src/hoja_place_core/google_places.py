"""Small injectable client for Google Places (New) Place Details requests."""

from .cost_policy import build_place_details_fields


class GooglePlacesClient:
    """Fetch Place Details with the shared, audited field selection."""

    def __init__(self, api_key, transport):
        self.api_key = api_key
        self.transport = transport

    def get_details(self, place_id):
        response = self.transport.get(
            f"https://places.googleapis.com/v1/places/{place_id}",
            headers={
                "X-Goog-Api-Key": self.api_key,
                "X-Goog-FieldMask": ",".join(build_place_details_fields()),
            },
            params={"languageCode": "zh-TW", "regionCode": "TW"},
            timeout=10,
        )
        response.raise_for_status()
        return response.json()


__all__ = ["GooglePlacesClient"]
