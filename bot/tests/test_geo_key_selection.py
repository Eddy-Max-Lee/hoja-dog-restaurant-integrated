import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

import myGeo


def test_maps_specific_key_takes_priority_over_generic_google_key(monkeypatch):
    monkeypatch.delenv("GOOGLE_MAPS_SERVER_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_PLACES_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "maps-specific-key")
    monkeypatch.setenv("GOOGLE_API_KEY", "generic-key")
    monkeypatch.setattr(myGeo.googlemaps, "Client", lambda key: {"key": key})

    manager = myGeo.GeoManager()

    assert manager.google_maps_api_key == "maps-specific-key"
    assert manager.google_maps_api_key_source == "GOOGLE_MAPS_API_KEY"
