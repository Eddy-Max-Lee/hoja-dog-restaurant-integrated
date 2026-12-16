from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

import myPostCrawl


def test_google_maps_crawler_defers_deep_review_scan(monkeypatch):
    calls = []

    class FakeGeoManager:
        def get_restaurant_from_google_map_link(self, url, **kwargs):
            calls.append((url, kwargs))
            return {
                "shop_name": "有有1969",
                "google_address": "台北市中山區遼寧街48號",
                "rating": "4.4",
                "gmap_link": url,
            }

    monkeypatch.setattr(myPostCrawl, "GeoManager", FakeGeoManager)

    result = myPostCrawl.PostManager.getGmapPost("https://maps.app.goo.gl/example")

    assert result[0] == "google_maps"
    assert calls == [
        (
            "https://maps.app.goo.gl/example",
            {"attach_super_bad": False},
        )
    ]
