from unittest.mock import Mock


from hoja_place_core.cost_policy import build_place_details_fields
from hoja_place_core.google_places import GooglePlacesClient


def test_get_details_uses_one_transport_call_and_complete_policy_mask():
    transport = Mock()
    response = Mock()
    response.json.return_value = {"id": "place-id"}
    transport.get.return_value = response
    client = GooglePlacesClient(api_key="test-key", transport=transport)

    detail = client.get_details("place-id")

    assert detail == {"id": "place-id"}
    assert transport.get.call_count == 1
    request = transport.get.call_args
    assert request.args == ("https://places.googleapis.com/v1/places/place-id",)
    assert request.kwargs["headers"]["X-Goog-Api-Key"] == "test-key"
    assert request.kwargs["headers"]["X-Goog-FieldMask"] == ",".join(
        build_place_details_fields()
    )
    assert "priceLevel" in request.kwargs["headers"]["X-Goog-FieldMask"]
    assert "parkingOptions" in request.kwargs["headers"]["X-Goog-FieldMask"]
    assert request.kwargs["params"] == {"languageCode": "zh-TW", "regionCode": "TW"}
    assert request.kwargs["timeout"] == 10
    response.raise_for_status.assert_called_once_with()
