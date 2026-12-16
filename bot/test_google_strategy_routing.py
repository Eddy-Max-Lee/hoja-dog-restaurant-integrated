#!/usr/bin/env python3
import sys

sys.path.append("/code/hoja_dog_integrated/bot/src")

from myGeo import GeoManager


def _build_geo():
    geo = GeoManager()
    captured = {"search_calls": []}

    class _MockGmaps:
        def geocode(self, query, language="zh-TW", region="tw"):
            return [{"geometry": {"location": {"lat": 25.033, "lng": 121.565}}}]

        def places(self, query, language="zh-TW"):
            return {
                "results": [
                    {
                        "name": "鼎泰豐 信義店",
                        "formatted_address": "台北市大安區信義路二段194號",
                        "place_id": "legacy_pid",
                        "rating": 4.6,
                        "geometry": {"location": {"lat": 25.033, "lng": 121.565}},
                    }
                ]
            }

        def place(self, place_id, language="zh-TW"):
            return {
                "result": {
                    "url": "https://www.google.com/maps/place/?q=place_id:legacy_pid",
                    "formatted_address": "台北市大安區信義路二段194號",
                    "rating": 4.6,
                    "geometry": {"location": {"lat": 25.033, "lng": 121.565}},
                    "reviews": [{"rating": 5, "text": "好吃"}, {"rating": 1, "text": "要排隊"}],
                }
            }

    geo._gmaps_client = _MockGmaps()

    def fake_text_search(query, max_count=8, location_bias=None):
        captured["search_calls"].append({"query": query, "location_bias": location_bias})
        return [
            {
                "id": "pid1",
                "displayName": {"text": "鼎泰豐 信義店"},
                "formattedAddress": "台北市大安區信義路二段194號",
                "location": {"latitude": 25.033, "longitude": 121.565},
                "rating": 4.6,
                "googleMapsUri": "https://www.google.com/maps/place/?q=place_id:pid1",
            }
        ]

    geo._places_new_text_search = fake_text_search
    geo._places_new_details = lambda place_id: {
        "googleMapsUri": "https://www.google.com/maps/place/?q=place_id:pid1",
        "formattedAddress": "台北市大安區信義路二段194號",
        "rating": 4.6,
        "location": {"latitude": 25.033, "longitude": 121.565},
        "reviews": [{"rating": 5, "text": {"text": "好吃"}}, {"rating": 1, "text": {"text": "要排隊"}}],
    }
    return geo, captured


def main():
    geo, captured = _build_geo()
    result = geo.enrich_restaurant_with_google("鼎泰豐", "台北市大安區信義路二段194號")
    assert result["gmap_link"] != "Unknown"
    assert captured["search_calls"], "robust flow should call text search"
    first = captured["search_calls"][0]
    assert first["query"] == "鼎泰豐"
    assert isinstance(first["location_bias"], dict), "robust flow should pass location bias when address is present"

    geo2, captured2 = _build_geo()
    result2 = geo2.enrich_restaurant_with_google("鼎泰豐", "台北市大安區信義路二段194號", strategy="legacy")
    assert result2["gmap_link"] != "Unknown"
    first2 = captured2["search_calls"][0]
    assert first2["query"].startswith("鼎泰豐 ")
    assert first2["location_bias"] is None

    print("RESULT=PASS: google strategy routing works (default robust / optional legacy)")


if __name__ == "__main__":
    main()
