#!/usr/bin/env python3
import sys

sys.path.append("/code/hoja_dog_integrated/bot/src")

from myGeo import GeoManager


def main():
    geo = GeoManager()
    geo._gmaps_client = object()
    geo._places_new_text_search = lambda query, max_count=8: [
        {
            "id": "pid_good",
            "displayName": {"text": "麗華園水餃"},
            "formattedAddress": "830高雄市鳳山區國興街2巷2號",
            "location": {"latitude": 22.6311, "longitude": 120.3521},
            "rating": 4.4,
            "googleMapsUri": "https://www.google.com/maps/place/?q=place_id:pid_good",
        },
        {
            "id": "pid_bad",
            "displayName": {"text": "麗華園早餐店"},
            "formattedAddress": "830高雄市鳳山區中山路10號",
            "location": {"latitude": 22.6400, "longitude": 120.3600},
            "rating": 3.8,
        },
    ]
    geo._places_new_details = lambda place_id: {
        "googleMapsUri": "https://www.google.com/maps/place/?q=place_id:pid_good",
        "formattedAddress": "830高雄市鳳山區國興街2巷2號",
        "rating": 4.4,
        "location": {"latitude": 22.6311, "longitude": 120.3521},
        "reviews": [
            {"rating": 5, "text": {"text": "很好吃"}},
            {"rating": 1, "text": {"text": "尖峰要排隊"}},
        ],
    }
    geo._fallback_geocode_nominatim = lambda addr: None

    class _G:
        def geocode(self, query, language="zh-TW", region="tw"):
            return [{"geometry": {"location": {"lat": 22.6310, "lng": 120.3520}}}]

    geo._gmaps_client = _G()

    result = geo.enrich_restaurant_with_google("麗華園水餃", "高雄市鳳山區國興街2巷2號")

    assert result["gmap_link"] == "https://www.google.com/maps/place/?q=place_id:pid_good"
    assert result["google_address"] == "830高雄市鳳山區國興街2巷2號"
    assert result["rating"] == "4.4"
    assert result["good_review"] == "很好吃"
    assert result["bad_review"] == "尖峰要排隊"
    assert result["latitude"] != "Unknown" and result["longitude"] != "Unknown"
    print("RESULT=PASS: selected place page link and store details")


if __name__ == "__main__":
    main()
