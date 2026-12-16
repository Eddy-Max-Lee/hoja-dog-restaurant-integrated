import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from web.main import app


class MockRealDictCursor:
    pass


class AccountPageTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.client.testing = True
        if hasattr(self.client, "_update_cookies_from_response"):
            self.client._update_cookies_from_response = lambda *args, **kwargs: None
        self.valid_user_id = "U00000000000000000000000000000000"

        self.mock_db_conn = MagicMock()
        self.mock_db_conn.commit = MagicMock()
        self.mock_db_conn.close = MagicMock()

        self.mock_cursor_plain = MagicMock()
        self.mock_cursor_plain.__enter__.return_value = self.mock_cursor_plain
        self.mock_cursor_plain.__exit__.return_value = None

        self.mock_cursor_dict = MagicMock()
        self.mock_cursor_dict.__enter__.return_value = self.mock_cursor_dict
        self.mock_cursor_dict.__exit__.return_value = None

        def cursor_factory_side_effect(*args, **kwargs):
            if kwargs.get("cursor_factory") == MockRealDictCursor:
                return self.mock_cursor_dict
            return self.mock_cursor_plain

        self.mock_db_conn.cursor.side_effect = cursor_factory_side_effect

        self.db_patcher = patch("web.main._get_db_connection", return_value=self.mock_db_conn)
        self.real_dict_patcher = patch("web.main.RealDictCursor", new=MockRealDictCursor)
        self.current_user_patcher = patch("web.main._current_user_id", return_value=self.valid_user_id)
        self.db_patcher.start()
        self.real_dict_patcher.start()
        self.current_user_patcher.start()
        self.addCleanup(self.db_patcher.stop)
        self.addCleanup(self.real_dict_patcher.stop)
        self.addCleanup(self.current_user_patcher.stop)

        with self.client.session_transaction() as sess:
            sess["line_user_id"] = self.valid_user_id
            sess["line_display_name"] = "Eddy Li"

    def test_account_page_renders_and_leaderboard_is_disabled(self):
        response = self.client.get(f"/u/{self.valid_user_id}/account")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Hoja 帳號管理".encode("utf-8"), response.data)
        self.assertIn("排行榜暫停開放".encode("utf-8"), response.data)
        self.assertIn("群組 Log".encode("utf-8"), response.data)
        self.assertNotIn("/u/leaderboard".encode("utf-8"), response.data)

    @patch("web.main._fetch_line_display_name", return_value="Eddy Li")
    @patch("web.main._get_or_create_user_preferences")
    def test_account_summary_returns_ok(self, mock_get_pref, mock_fetch_name):
        mock_get_pref.return_value = {"concern_points": "衛生"}
        self.mock_cursor_dict.fetchall.return_value = [
            {"notebook_id": f"personal:{self.valid_user_id}", "source_table_name": self.valid_user_id}
        ]
        self.mock_cursor_plain.fetchone.return_value = (12,)

        response = self.client.get(f"/u/{self.valid_user_id}/account/summary")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["ok"], True)
        self.assertEqual(payload["line_user_id"], self.valid_user_id)
        self.assertEqual(payload["line_name"], "Eddy Li")
        self.assertEqual(payload["dog_food"], 12)
        self.assertEqual(payload["hoja_level"], 2)
        self.assertEqual(payload["special_focus"], "衛生")

    def test_leaderboard_routes_are_disabled(self):
        page_response = self.client.get("/u/leaderboard")
        api_response = self.client.get("/api/leaderboard")

        self.assertEqual(page_response.status_code, 404)
        self.assertEqual(api_response.status_code, 503)
        self.assertEqual(api_response.get_json()["ok"], False)

    def test_account_logs_page_renders(self):
        response = self.client.get(f"/u/{self.valid_user_id}/account/logs")
        self.assertEqual(response.status_code, 200)
        self.assertIn("群組 Log".encode("utf-8"), response.data)

    def test_account_logs_data_returns_ok(self):
        self.mock_cursor_dict.fetchall.return_value = [
            {
                "id": 1,
                "actor_line_user_id": self.valid_user_id,
                "chat_type": "group",
                "chat_group_id": "C123",
                "chat_name": "晚餐群",
                "notebook_id": "group:C123",
                "source_table_name": "g_c123",
                "platform": "IG",
                "event_type": "shared_parse_result",
                "status": "success",
                "message": "牛肉麵大王",
                "source_url": "https://instagram.com/p/test",
                "detail_json": {"shop_name": "牛肉麵大王"},
                "created_at": __import__("datetime").datetime(2026, 3, 23, 12, 0, 0),
            }
        ]

        response = self.client.get(f"/u/{self.valid_user_id}/account/logs/data")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["ok"], True)
        self.assertEqual(len(payload["logs"]), 1)
        self.assertEqual(payload["logs"][0]["chat_name"], "晚餐群")
        self.assertEqual(payload["logs"][0]["detail"]["shop_name"], "牛肉麵大王")


if __name__ == "__main__":
    unittest.main()
