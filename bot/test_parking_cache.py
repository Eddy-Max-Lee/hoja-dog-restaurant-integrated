import unittest
from unittest.mock import patch, MagicMock
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "src")))

from parking_cache import fetch_nearby_parking_lots


class ParkingCacheTest(unittest.TestCase):
    @patch("parking_cache.requests.post")
    def test_fetch_nearby_parking_lots_extracts_capacity_and_vehicle_types(self, mock_post):
        mock_response = MagicMock()
        mock_response.ok = True
        mock_response.json.return_value = {
            "elements": [
                {
                    "type": "node",
                    "id": 101,
                    "lat": 25.04,
                    "lon": 121.53,
                    "tags": {
                        "name": "南京停車場",
                        "amenity": "parking",
                        "capacity": "120",
                        "capacity:motorcycle": "40",
                        "fee": "yes",
                    },
                },
                {
                    "type": "node",
                    "id": 202,
                    "lat": 25.041,
                    "lon": 121.531,
                    "tags": {
                        "name": "巷口機車格",
                        "amenity": "motorcycle_parking",
                    },
                },
            ]
        }
        mock_post.return_value = mock_response

        lots = fetch_nearby_parking_lots(25.04, 121.53, radius=500, mode="all")

        self.assertEqual(lots[0]["name"], "南京停車場")
        self.assertEqual(lots[0]["capacitySummary"], "汽車約 120 格｜機車約 40 格")
        self.assertIn("car", lots[0]["vehicleKinds"])
        self.assertIn("moto", lots[0]["vehicleKinds"])
        self.assertEqual(lots[1]["name"], "巷口機車格")
        self.assertEqual(lots[1]["capacitySummary"], "")
        self.assertEqual(lots[1]["vehicleKinds"], ["moto"])

    @patch("parking_cache.requests.post")
    def test_fetch_nearby_parking_lots_expands_radius_when_results_too_few(self, mock_post):
        first_response = MagicMock()
        first_response.ok = True
        first_response.json.return_value = {
            "elements": [
                {
                    "type": "node",
                    "id": 1,
                    "lat": 25.04,
                    "lon": 121.53,
                    "tags": {"name": "A 停車場", "amenity": "parking"},
                }
            ]
        }

        expanded_elements = []
        for idx in range(12):
            expanded_elements.append(
                {
                    "type": "node",
                    "id": idx + 10,
                    "lat": 25.04 + idx * 0.0001,
                    "lon": 121.53 + idx * 0.0001,
                    "tags": {"name": f"停車場 {idx}", "amenity": "parking"},
                }
            )
        second_response = MagicMock()
        second_response.ok = True
        second_response.json.return_value = {"elements": expanded_elements}
        mock_post.side_effect = [first_response, second_response]

        lots = fetch_nearby_parking_lots(25.04, 121.53, radius=500, mode="car", limit=24)

        self.assertEqual(len(lots), 12)
        self.assertEqual(mock_post.call_count, 2)
        first_query = mock_post.call_args_list[0].kwargs["data"]
        second_query = mock_post.call_args_list[1].kwargs["data"]
        self.assertIn("around:500", first_query)
        self.assertIn("around:800", second_query)


if __name__ == "__main__":
    unittest.main()
