import unittest
from unittest.mock import patch, MagicMock, call
import os
import sys

# Add the parent directory to the path to allow importing main
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# Import the Flask app and functions from main.py
from datetime import datetime, timedelta, timezone

from web.main import (
    app, _get_db_connection, _resolve_notebook, _is_valid_notebook_id,
    _get_current_notebook_id_for_user, _resolve_open_state, _build_opening_hours_view_model,
)

TW = timezone(timedelta(hours=8))


def _period(open_day, open_hour, close_day, close_hour, close_minute=0):
    return {
        'open': {'day': open_day, 'hour': open_hour, 'minute': 0},
        'close': {'day': close_day, 'hour': close_hour, 'minute': close_minute},
    }


class OpenStateTest(unittest.TestCase):
    """營業狀態一律以現在時間比對 periods 算出，不看抓取當下的 open_now 快照。"""

    def test_open_during_business_hours(self):
        # 週三 15:00，營業 11:00-21:00
        state = _resolve_open_state(
            {'periods': [_period(3, 11, 3, 21)]},
            now=datetime(2026, 9, 16, 15, 0, tzinfo=TW),
        )
        self.assertEqual(state['state'], 'open')
        self.assertEqual(state['label'], '營業中')
        self.assertEqual(state['detail'], '21:00 打烊')

    def test_stale_open_now_snapshot_is_ignored(self):
        # 抓取當下存的是「沒開」，但現在其實在營業時段內
        state = _resolve_open_state(
            {'open_now': False, 'periods': [_period(3, 11, 3, 21)]},
            now=datetime(2026, 9, 16, 15, 0, tzinfo=TW),
        )
        self.assertEqual(state['state'], 'open')

    def test_closing_soon_within_an_hour(self):
        state = _resolve_open_state(
            {'periods': [_period(3, 11, 3, 21)]},
            now=datetime(2026, 9, 16, 20, 30, tzinfo=TW),
        )
        self.assertEqual(state['state'], 'closing_soon')
        self.assertEqual(state['detail'], '21:00 打烊')

    def test_closed_before_opening_says_today(self):
        state = _resolve_open_state(
            {'periods': [_period(3, 11, 3, 21)]},
            now=datetime(2026, 9, 16, 9, 0, tzinfo=TW),
        )
        self.assertEqual(state['state'], 'closed')
        self.assertEqual(state['detail'], '今天 11:00 營業')

    def test_closed_after_hours_says_tomorrow(self):
        state = _resolve_open_state(
            {'periods': [_period(3, 11, 3, 21), _period(4, 11, 4, 21)]},
            now=datetime(2026, 9, 16, 22, 0, tzinfo=TW),
        )
        self.assertEqual(state['state'], 'closed')
        self.assertEqual(state['detail'], '明天 11:00 營業')

    def test_closed_on_day_off_names_the_weekday(self):
        # 只有週五營業，現在是週三
        state = _resolve_open_state(
            {'periods': [_period(5, 11, 5, 21)]},
            now=datetime(2026, 9, 16, 12, 0, tzinfo=TW),
        )
        self.assertEqual(state['state'], 'closed')
        self.assertEqual(state['detail'], '週五 11:00 營業')

    def test_crosses_midnight_still_open_after_midnight(self):
        # 週三 18:00 開到週四 02:00，現在是週四 00:30（還剩 90 分）
        state = _resolve_open_state(
            {'periods': [_period(3, 18, 4, 2)]},
            now=datetime(2026, 9, 17, 0, 30, tzinfo=TW),
        )
        self.assertEqual(state['state'], 'open')
        self.assertEqual(state['detail'], '02:00 打烊')

    def test_closing_soon_boundary_is_one_hour(self):
        # 剛好剩 60 分鐘算「即將打烊」
        state = _resolve_open_state(
            {'periods': [_period(3, 18, 4, 2)]},
            now=datetime(2026, 9, 17, 1, 0, tzinfo=TW),
        )
        self.assertEqual(state['state'], 'closing_soon')

    def test_crosses_week_boundary(self):
        # 週六 20:00 開到週日 05:00，現在是週日 01:00（還剩 4 小時）
        state = _resolve_open_state(
            {'periods': [_period(6, 20, 0, 5)]},
            now=datetime(2026, 9, 20, 1, 0, tzinfo=TW),
        )
        self.assertEqual(state['state'], 'open')
        self.assertEqual(state['detail'], '05:00 打烊')

    def test_always_open(self):
        state = _resolve_open_state(
            {'periods': [{'open': {'day': 0, 'hour': 0, 'minute': 0}}]},
            now=datetime(2026, 9, 16, 3, 0, tzinfo=TW),
        )
        self.assertEqual(state['state'], 'open')
        self.assertEqual(state['label'], '24 小時營業')

    def test_without_periods_no_status_is_claimed(self):
        # 舊資料只有 open_now 快照時，寧可不顯示，也不顯示會過期的答案
        for structured in ({'open_now': True}, {'open_now': False}, {}, None):
            state = _resolve_open_state(structured, now=datetime(2026, 9, 16, 15, 0, tzinfo=TW))
            self.assertEqual(state['state'], 'unknown')
            self.assertEqual(state['label'], '')

    def test_uses_the_restaurant_local_timezone(self):
        # 東京的店，當地 11:00-21:00。台北 15:00 = 東京 16:00 → 營業中
        tokyo = {'utc_offset_minutes': 540, 'periods': [_period(3, 11, 3, 21)]}
        state = _resolve_open_state(tokyo, now=datetime(2026, 9, 16, 15, 0, tzinfo=TW))
        self.assertEqual(state['state'], 'open')
        self.assertIn('當地時間', state['detail'])

    def test_same_instant_differs_between_timezones(self):
        # 同一個瞬間：東京已打烊（21:30），台北還在營業（20:30）
        moment = datetime(2026, 9, 16, 20, 30, tzinfo=TW)
        tokyo = _resolve_open_state(
            {'utc_offset_minutes': 540, 'periods': [_period(3, 11, 3, 21), _period(4, 11, 4, 21)]},
            now=moment,
        )
        taipei = _resolve_open_state(
            {'utc_offset_minutes': 480, 'periods': [_period(3, 11, 3, 21)]},
            now=moment,
        )
        self.assertEqual(tokyo['state'], 'closed')
        self.assertEqual(taipei['state'], 'closing_soon')

    def test_local_time_marker_only_shown_for_foreign_places(self):
        taipei = _resolve_open_state(
            {'utc_offset_minutes': 480, 'periods': [_period(3, 11, 3, 21)]},
            now=datetime(2026, 9, 16, 15, 0, tzinfo=TW),
        )
        self.assertNotIn('當地時間', taipei['detail'])

    def test_missing_or_bogus_offset_falls_back_to_taipei(self):
        for structured in ({'periods': [_period(3, 11, 3, 21)]},
                           {'utc_offset_minutes': None, 'periods': [_period(3, 11, 3, 21)]},
                           {'utc_offset_minutes': 99999, 'periods': [_period(3, 11, 3, 21)]},
                           {'utc_offset_minutes': 'abc', 'periods': [_period(3, 11, 3, 21)]}):
            state = _resolve_open_state(structured, now=datetime(2026, 9, 16, 15, 0, tzinfo=TW))
            self.assertEqual(state['state'], 'open', structured)
            self.assertNotIn('當地時間', state['detail'])

    def test_view_model_exposes_state_for_styling(self):
        view = _build_opening_hours_view_model({'periods': [_period(3, 11, 3, 21)]})
        self.assertIn(view['openState'], {'open', 'closed', 'closing_soon', '24h'})
        self.assertEqual(view['openNowLabel'] == '', view['openState'] == 'unknown')


# Mock RealDictCursor from psycopg2.extras
class MockRealDictCursor:
    pass

class HojaAppTest(unittest.TestCase):

    def setUp(self):
        self.env_patch = patch.dict(os.environ)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.app = app.test_client()
        self.app.testing = True
        if hasattr(self.app, "_update_cookies_from_response"):
            self.app._update_cookies_from_response = lambda *args, **kwargs: None
        os.environ['FLASK_SECRET_KEY'] = 'test_secret_key'
        os.environ['LINE_CHANNEL_ID'] = 'test_line_channel_id'
        os.environ['LINE_CHANNEL_SECRET'] = 'test_line_channel_secret'
        os.environ['POSTGRES_DB'] = 'test_db'
        os.environ['POSTGRES_USER'] = 'test_user'
        os.environ['POSTGRES_PASSWORD'] = 'test_password'
        os.environ['POSTGRES_HOST'] = 'localhost'
        os.environ['POSTGRES_PORT'] = '5432'
        self.valid_user_id = 'Utestuser1234567890123456789012345'
        self.valid_notebook_id = f'personal:{self.valid_user_id}'

        # Mock database connection and cursors
        self.mock_db_conn = MagicMock()
        self.mock_db_conn.commit = MagicMock() # Ensure commit can be called
        self.mock_db_conn.close = MagicMock() # Ensure close can be called
        
        self.mock_cursor_plain = MagicMock() # For regular cursors (returns tuples)
        self.mock_cursor_plain.__enter__.return_value = self.mock_cursor_plain # Make it a context manager
        self.mock_cursor_plain.__exit__.return_value = None

        self.mock_cursor_dict = MagicMock()  # For RealDictCursors (returns dicts)
        self.mock_cursor_dict.__enter__.return_value = self.mock_cursor_dict # Make it a context manager
        self.mock_cursor_dict.__exit__.return_value = None


        # Custom side effect for conn.cursor() to return different mocks
        def cursor_factory_side_effect(*args, **kwargs):
            if kwargs.get('cursor_factory') == MockRealDictCursor:
                return self.mock_cursor_dict
            return self.mock_cursor_plain
        
        self.mock_db_conn.cursor.side_effect = cursor_factory_side_effect

        # Patch _get_db_connection to return our mock connection
        self.patcher_get_db_connection = patch('web.main._get_db_connection', return_value=self.mock_db_conn)
        self.patcher_get_db_connection.start()
        self.addCleanup(self.patcher_get_db_connection.stop)

        self.patcher_current_user = patch('web.main._current_user_id', return_value=self.valid_user_id)
        self.patcher_current_user.start()
        self.addCleanup(self.patcher_current_user.stop)

        # Patch RealDictCursor import itself to our MockRealDictCursor
        self.patcher_realdictcursor = patch('web.main.RealDictCursor', new=MockRealDictCursor)
        self.patcher_realdictcursor.start()
        self.addCleanup(self.patcher_realdictcursor.stop)
        shared_cursor_patch = patch('notebook_access.RealDictCursor', new=MockRealDictCursor)
        shared_cursor_patch.start()
        self.addCleanup(shared_cursor_patch.stop)

    def tearDown(self):
        pass

    @patch('web.main._require_admin_user', return_value=('Uadmin', None))
    @patch('web.main._ensure_admin_tables')
    def test_admin_config_api_accepts_gemini_cli_enabled(self, mock_ensure_admin_tables, mock_require_admin_user):
        response = self.app.post(
            '/u/admin/config',
            json={'items': {'gemini_cli_enabled': '1'}},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {'ok': True})
        self.mock_cursor_plain.execute.assert_called_with(
            """
                    INSERT INTO hoja_global_config (config_key, config_value, updated_at)
                    VALUES (%s, %s, NOW())
                    ON CONFLICT (config_key) DO UPDATE SET
                        config_value = EXCLUDED.config_value,
                        updated_at = NOW()
                    """,
            ('gemini_cli_enabled', '1'),
        )
        self.mock_db_conn.commit.assert_called()

    def test_is_valid_notebook_id(self):
        self.assertTrue(_is_valid_notebook_id(self.valid_notebook_id))
        self.assertFalse(_is_valid_notebook_id('invalid:notebook:id'))
        self.assertFalse(_is_valid_notebook_id('personal:/draw'))
        self.assertFalse(_is_valid_notebook_id(''))
        self.assertFalse(_is_valid_notebook_id(None))

    @patch('web.main._get_or_create_user_preferences')
    @patch('web.main._fetch_line_display_name', return_value='Test User')
    @patch('web.main._create_review_table_if_missing')
    @patch('web.main._ensure_notebook_registry_table')
    @patch('web.main._ensure_notebook_hidden_table')
    @patch('web.main._ensure_notebook_members_table')
    def test_resolve_notebook_valid_personal(self, mock_ensure_members, mock_ensure_hidden, mock_ensure_registry, mock_create_table, mock_fetch_name, mock_get_or_create_prefs):
        mock_get_or_create_prefs.return_value = {'line_user_id': self.valid_user_id}
        
        with app.test_request_context():
            # Mock for _upsert_personal_notebook's fetchone (regular cursor)
            # This is for `cursor.execute("SELECT notebook_name FROM hoja_notebooks WHERE notebook_id = %s", (notebook_id,))`
            # and `cursor.execute("SELECT 1 FROM hoja_notebook_members WHERE ...")`
            self.mock_cursor_plain.fetchone.side_effect = [
                ('我的收藏',), # _upsert_personal_notebook: get notebook_name
                None, # _ensure_notebook_members_table: no existing member
            ]
            self.mock_cursor_plain.fetchall.return_value = [] # for _build_unique_notebook_name

            # Mock for _resolve_notebook's initial fetch (RealDictCursor)
            # This is for `cursor.execute("SELECT ... FROM hoja_notebooks WHERE notebook_id = %s", (notebook_id,))`
            self.mock_cursor_dict.fetchone.side_effect = [
                {'notebook_id': self.valid_notebook_id, 'notebook_name': '我的收藏', 'notebook_type': 'personal', 'owner_user_id': self.valid_user_id, 'owner_group_id': None, 'source_table_name': self.valid_user_id},
                None # for _ensure_notebook_hidden_table (inside _resolve_notebook after fetching notebook)
            ]

            notebook = _resolve_notebook(self.mock_db_conn, self.valid_user_id, self.valid_notebook_id)
            self.assertIsNotNone(notebook)
            self.assertEqual(notebook['notebook_id'], self.valid_notebook_id)
            self.assertEqual(notebook['notebook_type'], 'personal')
            mock_ensure_registry.assert_called()
            mock_create_table.assert_called()
            mock_ensure_hidden.assert_called()
            self.mock_db_conn.commit.assert_called()


    @patch('web.main._get_or_create_user_preferences')
    @patch('web.main._fetch_line_display_name', return_value='Test User')
    @patch('web.main._create_review_table_if_missing')
    @patch('web.main._ensure_notebook_registry_table')
    @patch('web.main._ensure_notebook_hidden_table')
    @patch('web.main._ensure_notebook_members_table')
    def test_resolve_notebook_invalid_id_is_denied(self, mock_ensure_members, mock_ensure_hidden, mock_ensure_registry, mock_create_table, mock_fetch_name, mock_get_or_create_prefs):
        mock_get_or_create_prefs.return_value = {'line_user_id': self.valid_user_id}

        with app.test_request_context():
            # Mock for _upsert_personal_notebook's fetchone (regular cursor)
            self.mock_cursor_plain.fetchone.side_effect = [
                ('我的收藏',), # _upsert_personal_notebook: get notebook_name
                None, # _ensure_notebook_members_table: no existing member (within _upsert_personal_notebook)
                None, # _ensure_notebook_hidden_table: no hidden notebook (inside _resolve_notebook, after fallback)
            ]
            self.mock_cursor_plain.fetchall.return_value = [] # for _build_unique_notebook_name

            # Mock for _resolve_notebook's initial fetch with invalid ID (RealDictCursor)
            self.mock_cursor_dict.fetchone.side_effect = [
                None, # initial fetch with invalid ID
                # Mock for _resolve_notebook's fallback fetch (RealDictCursor)
                {'notebook_id': self.valid_notebook_id, 'notebook_name': '我的收藏', 'notebook_type': 'personal', 'owner_user_id': self.valid_user_id, 'owner_group_id': None, 'source_table_name': self.valid_user_id},
            ]

            notebook = _resolve_notebook(self.mock_db_conn, self.valid_user_id, 'personal:/draw')
            self.assertIsNone(notebook)
            mock_create_table.assert_not_called()
            self.mock_db_conn.commit.assert_not_called()


    @patch('web.main._get_db_connection') 
    @patch('web.main._get_or_create_user_preferences')
    @patch('web.main._resolve_notebook')
    @patch('web.main._get_current_notebook_id_for_user')
    def test_user_map_route_with_invalid_notebook_id(self, mock_get_current_notebook_id_for_user, mock_resolve_notebook, mock_get_or_create_user_preferences, mock_get_db_connection_local):
        # The global patcher for _get_db_connection is active, so this local patch is not strictly needed
        # and mock_get_db_connection_local will be the global mock_db_conn here.
        # Ensure it returns the mock_db_conn we set up globally
        mock_get_db_connection_local.return_value = self.mock_db_conn

        mock_get_or_create_user_preferences.return_value = {'line_user_id': self.valid_user_id, 'last_center_lat': 24.7, 'last_center_lng': 120.9}
        mock_get_current_notebook_id_for_user.return_value = self.valid_notebook_id # Mock user's current notebook
        
        # Mock _resolve_notebook to return a valid notebook for the fallback logic in user_map
        mock_resolve_notebook.return_value = {'notebook_id': self.valid_notebook_id, 'notebook_name': '我的收藏', 'notebook_type': 'personal', 'source_table_name': 'mock_table'}

        with self.app.session_transaction() as sess:
            sess['line_user_id'] = self.valid_user_id

        response = self.app.get(f'/u/{self.valid_user_id}?notebook_id=personal:/draw')
        self.assertEqual(response.status_code, 404)
        mock_resolve_notebook.assert_not_called()
        mock_get_current_notebook_id_for_user.assert_not_called()

    @patch('web.main._get_db_connection')
    @patch('web.main._get_or_create_user_preferences')
    @patch('web.main._resolve_notebook')
    @patch('web.main._get_current_notebook_id_for_user')
    def test_user_map_route_preserves_chat_context(self, mock_get_current_notebook_id_for_user, mock_resolve_notebook, mock_get_or_create_user_preferences, mock_get_db_connection_local):
        mock_get_db_connection_local.return_value = self.mock_db_conn
        mock_get_or_create_user_preferences.return_value = {'line_user_id': self.valid_user_id, 'last_center_lat': 24.7, 'last_center_lng': 120.9}
        mock_get_current_notebook_id_for_user.return_value = self.valid_notebook_id
        mock_resolve_notebook.return_value = {'notebook_id': self.valid_notebook_id, 'notebook_name': '我的收藏', 'notebook_type': 'personal', 'source_table_name': 'mock_table'}

        with self.app.session_transaction() as sess:
            sess['line_user_id'] = self.valid_user_id

        response = self.app.get(f'/u/{self.valid_user_id}?notebook_id={self.valid_notebook_id}&chat_context=group&chat_group_id=C1234567890')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'const initialChatContext = "group";', response.data)
        self.assertIn(b'const initialChatGroupId = "C1234567890";', response.data)

    @patch('web.main._get_db_connection')
    @patch('web.main._get_or_create_user_preferences')
    @patch('web.main._resolve_notebook')
    @patch('web.main._get_current_notebook_id_for_user')
    def test_user_map_route_supports_ui_switching(self, mock_get_current_notebook_id_for_user, mock_resolve_notebook, mock_get_or_create_user_preferences, mock_get_db_connection_local):
        mock_get_db_connection_local.return_value = self.mock_db_conn
        mock_get_or_create_user_preferences.return_value = {'line_user_id': self.valid_user_id, 'last_center_lat': 24.7, 'last_center_lng': 120.9}
        mock_get_current_notebook_id_for_user.return_value = self.valid_notebook_id
        mock_resolve_notebook.return_value = {'notebook_id': self.valid_notebook_id, 'notebook_name': '我的收藏', 'notebook_type': 'personal', 'source_table_name': 'mock_table'}

        with self.app.session_transaction() as sess:
            sess['line_user_id'] = self.valid_user_id

        response_v1 = self.app.get(f'/u/{self.valid_user_id}?ui=v1')
        self.assertEqual(response_v1.status_code, 200)
        self.assertEqual(response_v1.headers.get('X-Hoja-UI-Version'), 'v1')

        response_v2 = self.app.get(f'/u/{self.valid_user_id}?ui=v2')
        self.assertEqual(response_v2.status_code, 200)
        self.assertEqual(response_v2.headers.get('X-Hoja-UI-Version'), 'v2')

        response_default = self.app.get(f'/u/{self.valid_user_id}')
        self.assertEqual(response_default.status_code, 200)
        self.assertEqual(response_default.headers.get('X-Hoja-UI-Version'), 'v2')

        response_invalid = self.app.get(f'/u/{self.valid_user_id}?ui=preview')
        self.assertEqual(response_invalid.status_code, 200)
        self.assertEqual(response_invalid.headers.get('X-Hoja-UI-Version'), 'v2')

    @patch('web.main._fetch_location_detail_for_notebook')
    @patch('web.main._resolve_notebook')
    @patch('web.main._get_db_connection')
    def test_restaurant_detail_route_renders(self, mock_get_db_connection_local, mock_resolve_notebook, mock_fetch_detail):
        mock_get_db_connection_local.return_value = self.mock_db_conn
        mock_resolve_notebook.return_value = {
            'notebook_id': self.valid_notebook_id,
            'notebook_name': '我的收藏',
            'notebook_type': 'personal',
            'source_table_name': 'mock_table',
        }
        mock_fetch_detail.return_value = {
            'locationId': 'loc123',
            'title': '牛肉麵大王',
            'address': '台北市中山區南京東路 1 號',
            'userReview': '湯頭濃郁，麵體有勁。',
            'recommendedDish': '紅燒牛肉麵',
            'promoSummary': '加麵不加價',
            'googleSummary': '顧客喜歡濃郁湯頭，部分評論提到尖峰時段需要排隊。',
            'openingHoursText': '11:00-20:30',
            'bookingUrl': 'https://example.com/book',
            'googleUrl': 'https://maps.google.com/',
            'postUrl': 'https://instagram.com/p/test',
            'googleRating': 4.3,
            'googleRatingCount': 88,
            'lat': 25.04,
            'lng': 121.53,
        }

        with self.app.session_transaction() as sess:
            sess['line_user_id'] = self.valid_user_id

        response = self.app.get(f'/u/{self.valid_user_id}/restaurants/loc123?notebook_id={self.valid_notebook_id}')
        self.assertEqual(response.status_code, 200)
        self.assertIn('牛肉麵大王'.encode('utf-8'), response.data)
        self.assertIn('附近停車'.encode('utf-8'), response.data)
        self.assertIn('Google 口碑'.encode('utf-8'), response.data)
        # 主行動是導航，停車降為次要按鈕
        self.assertIn('導航前往'.encode('utf-8'), response.data)
        # 星等只呈現一次數字，不再畫五顆星
        self.assertIn('<em>★</em> 4.3'.encode('utf-8'), response.data)
        self.assertNotIn('class="star'.encode('utf-8'), response.data)
        # 不阻擋使用者縮放
        self.assertNotIn('maximum-scale'.encode('utf-8'), response.data)

    @patch('web.main._fetch_location_detail_for_notebook')
    @patch('web.main._resolve_notebook')
    @patch('web.main._get_db_connection')
    def test_restaurant_detail_route_renders_opening_hours_chart_and_dish_list(self, mock_get_db_connection_local, mock_resolve_notebook, mock_fetch_detail):
        mock_get_db_connection_local.return_value = self.mock_db_conn
        mock_resolve_notebook.return_value = {
            'notebook_id': self.valid_notebook_id,
            'notebook_name': '我的收藏',
            'notebook_type': 'personal',
            'source_table_name': 'mock_table',
        }
        mock_fetch_detail.return_value = {
            'locationId': 'loc123',
            'title': '牛肉麵大王',
            'address': '台北市中山區南京東路 1 號',
            'recommendedDish': '紅燒牛肉麵、滷味拼盤\n豆干',
            'openingHoursText': '目前營業中；星期一: 11:00-20:30',
            'openingHoursStructured': {
                'open_now': True,
                'weekday_descriptions': [
                    '星期一: 11:00-20:30',
                    '星期二: 11:00-20:30',
                    '星期三: 11:00-20:30',
                ],
            },
            'lat': 25.04,
            'lng': 121.53,
        }

        with self.app.session_transaction() as sess:
            sess['line_user_id'] = self.valid_user_id

        response = self.app.get(f'/u/{self.valid_user_id}/restaurants/loc123?notebook_id={self.valid_notebook_id}')
        self.assertEqual(response.status_code, 200)
        # 沒有 periods 的舊資料不再宣稱「目前營業中」（那是抓取當下的快照）
        self.assertNotIn('目前營業中</span>'.encode('utf-8'), response.data)
        # 營業時間預設收合，只顯示今天，點擊才展開本週
        self.assertIn('aria-expanded="false"'.encode('utf-8'), response.data)
        self.assertIn('id="hoursBox"'.encode('utf-8'), response.data)
        # 餐點改成 chip，且不標價格
        self.assertIn('<b>紅燒牛肉麵</b>'.encode('utf-8'), response.data)
        self.assertIn('<b>滷味拼盤</b>'.encode('utf-8'), response.data)
        self.assertIn('網友常提到的餐點'.encode('utf-8'), response.data)

    @patch('web.main._fetch_location_detail_for_notebook')
    @patch('web.main._resolve_notebook')
    @patch('web.main._get_db_connection')
    def test_restaurant_parking_route_renders(self, mock_get_db_connection_local, mock_resolve_notebook, mock_fetch_detail):
        mock_get_db_connection_local.return_value = self.mock_db_conn
        mock_resolve_notebook.return_value = {
            'notebook_id': self.valid_notebook_id,
            'notebook_name': '我的收藏',
            'notebook_type': 'personal',
            'source_table_name': 'mock_table',
        }
        mock_fetch_detail.return_value = {
            'locationId': 'loc123',
            'title': '牛肉麵大王',
            'address': '台北市中山區南京東路 1 號',
            'googleUrl': 'https://maps.google.com/',
            'lat': 25.04,
            'lng': 121.53,
            'parkingCacheJson': [{'id': 'lot-1', 'name': '南京停車場', 'lat': 25.0401, 'lng': 121.5302, 'distance': 120}],
        }

        with self.app.session_transaction() as sess:
            sess['line_user_id'] = self.valid_user_id

        response = self.app.get(f'/u/{self.valid_user_id}/restaurants/loc123/parking?notebook_id={self.valid_notebook_id}')
        self.assertEqual(response.status_code, 200)
        self.assertIn('附近停車'.encode('utf-8'), response.data)
        self.assertIn('目前選定停車場'.encode('utf-8'), response.data)
        self.assertIn('重新搜索'.encode('utf-8'), response.data)
        self.assertNotIn('打開停車大聲公'.encode('utf-8'), response.data)
        self.assertNotIn('OSM 開啟'.encode('utf-8'), response.data)

    @patch('web.main._queue_location_parking_refresh')
    @patch('web.main._fetch_location_detail_for_notebook')
    @patch('web.main._resolve_notebook')
    @patch('web.main._get_db_connection')
    def test_restaurant_parking_refresh_route_starts_background_refresh(self, mock_get_db_connection_local, mock_resolve_notebook, mock_fetch_detail, mock_queue_refresh):
        mock_get_db_connection_local.return_value = self.mock_db_conn
        mock_resolve_notebook.return_value = {
            'notebook_id': self.valid_notebook_id,
            'notebook_name': '我的收藏',
            'notebook_type': 'personal',
            'source_table_name': 'mock_table',
        }
        mock_fetch_detail.return_value = {
            'locationId': 'loc123',
            'title': '牛肉麵大王',
            'address': '台北市中山區南京東路 1 號',
            'lat': 25.04,
            'lng': 121.53,
        }
        mock_queue_refresh.return_value = {'refreshing': True}

        with self.app.session_transaction() as sess:
            sess['line_user_id'] = self.valid_user_id

        response = self.app.post(
            f'/u/{self.valid_user_id}/restaurants/loc123/parking/refresh?notebook_id={self.valid_notebook_id}'
        )
        self.assertEqual(response.status_code, 202)
        payload = response.get_json()
        self.assertEqual(payload['ok'], True)
        self.assertEqual(payload['refreshing'], True)
        mock_queue_refresh.assert_called_once()

    @patch('web.main._fetch_location_detail_for_notebook')
    @patch('web.main._resolve_notebook')
    @patch('web.main._get_db_connection')
    def test_restaurant_parking_cache_route_returns_cached_lots(self, mock_get_db_connection_local, mock_resolve_notebook, mock_fetch_detail):
        mock_get_db_connection_local.return_value = self.mock_db_conn
        mock_resolve_notebook.return_value = {
            'notebook_id': self.valid_notebook_id,
            'notebook_name': '我的收藏',
            'notebook_type': 'personal',
            'source_table_name': 'mock_table',
        }
        mock_fetch_detail.return_value = {
            'locationId': 'loc123',
            'title': '牛肉麵大王',
            'address': '台北市中山區南京東路 1 號',
            'lat': 25.04,
            'lng': 121.53,
            'parkingCacheJson': [{'id': 'lot-1', 'name': '南京停車場', 'distance': 120}],
            'parkingCacheUpdatedAt': '2026-04-09T00:00:00+00:00',
        }

        with self.app.session_transaction() as sess:
            sess['line_user_id'] = self.valid_user_id

        response = self.app.get(
            f'/u/{self.valid_user_id}/restaurants/loc123/parking/cache?notebook_id={self.valid_notebook_id}'
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload['ok'], True)
        self.assertEqual(payload['lots'][0]['name'], '南京停車場')

    @patch('web.main._switch_notebook_for_chat_context')
    @patch('web.main._resolve_notebook')
    def test_switch_current_notebook_route(self, mock_resolve_notebook, mock_switch):
        with self.app.session_transaction() as sess:
            sess['line_user_id'] = self.valid_user_id

        mock_resolve_notebook.return_value = {
            'notebook_id': self.valid_notebook_id,
            'notebook_name': '我的收藏',
            'notebook_type': 'personal',
            'owner_user_id': self.valid_user_id,
            'source_table_name': 'mock_table',
        }
        mock_switch.return_value = {
            'current_notebook_id': self.valid_notebook_id,
            'notebook': {
                'notebook_id': self.valid_notebook_id,
                'notebook_name': '我的收藏',
                'notebook_type': 'personal',
            },
            'chat_context': 'user',
            'created_group_copy': False,
        }

        response = self.app.post('/notebooks/switch_current', json={
            'line_user_id': self.valid_user_id,
            'notebook_id': self.valid_notebook_id,
            'chat_context': 'user',
        })

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload['ok'], True)
        self.assertEqual(payload['current_notebook_id'], self.valid_notebook_id)
        mock_switch.assert_called_once()
        self.mock_db_conn.commit.assert_called()

    @patch('web.main._get_db_connection')
    @patch('web.main._resolve_notebook_for_poll')
    def test_poll_page_route_renders(self, mock_resolve_notebook_for_poll, mock_get_db_connection_local):
        mock_get_db_connection_local.return_value = self.mock_db_conn
        mock_resolve_notebook_for_poll.return_value = {
            'notebook_id': 'group:C1234567890',
            'notebook_name': '群組晚餐局',
            'notebook_type': 'group',
            'owner_group_id': 'C1234567890',
            'source_table_name': 'g_C1234567890',
        }

        with self.app.session_transaction() as sess:
            sess['line_user_id'] = self.valid_user_id

        response = self.app.get('/u/polls?notebook_id=group:C1234567890&group_id=C1234567890')
        self.assertEqual(response.status_code, 200)
        self.assertIn('貪吃狗投票'.encode('utf-8'), response.data)
        self.assertIn('const initialNotebookId = "group:C1234567890";'.encode('utf-8'), response.data)

    @patch('web.main._fetch_location_detail_for_notebook')
    @patch('web.main._resolve_notebook')
    def test_restaurant_detail_renders_one_gemini_reputation_block(self, mock_resolve_notebook, mock_fetch_detail):
        mock_resolve_notebook.return_value = {
            'notebook_id': self.valid_notebook_id,
            'notebook_name': '我的收藏',
            'notebook_type': 'personal',
            'source_table_name': 'mock_table',
        }
        mock_fetch_detail.return_value = {
            'locationId': 'loc-gemini',
            'title': '慧茗精緻美食',
            'address': '高雄市苓雅區三多二路61號',
            'googleSummary': '顧客喜歡酥脆排骨與古早味餐點。',
            'lat': 22.62,
            'lng': 120.32,
        }

        with self.app.session_transaction() as sess:
            sess['line_user_id'] = self.valid_user_id

        response = self.app.get(
            f'/u/{self.valid_user_id}/restaurants/loc-gemini?notebook_id={self.valid_notebook_id}'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.count('Google 口碑'.encode('utf-8')), 1)
        self.assertIn('顧客喜歡酥脆排骨與古早味餐點。'.encode('utf-8'), response.data)
        self.assertNotIn('好評重點'.encode('utf-8'), response.data)
        self.assertNotIn('差評重點'.encode('utf-8'), response.data)

    @patch('web.main._fetch_location_detail_for_notebook')
    @patch('web.main._resolve_notebook')
    def test_restaurant_detail_hides_google_reputation_without_gemini(self, mock_resolve_notebook, mock_fetch_detail):
        mock_resolve_notebook.return_value = {
            'notebook_id': self.valid_notebook_id,
            'notebook_name': '我的收藏',
            'notebook_type': 'personal',
            'source_table_name': 'mock_table',
        }
        mock_fetch_detail.return_value = {
            'locationId': 'loc-no-gemini',
            'title': '沒有摘要的店',
            'address': '台北市中山區測試路1號',
            'googleSummary': None,
            'lat': 25.04,
            'lng': 121.53,
        }

        with self.app.session_transaction() as sess:
            sess['line_user_id'] = self.valid_user_id

        response = self.app.get(
            f'/u/{self.valid_user_id}/restaurants/loc-no-gemini?notebook_id={self.valid_notebook_id}'
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('Google 口碑'.encode('utf-8'), response.data)

if __name__ == '__main__':
    unittest.main()


class TemplateWidthConstraintTest(unittest.TestCase):
    """停車清單是橫向捲動的，很容易把整個版面撐寬。

    grid 軌道預設以子元素 min-content 為下限，`overflow-x: auto` 在 min-width:auto
    的子元素上不會生效——這幾條規則掉了，頁面就會橫向溢出。
    """

    def _read(self, name):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates', name)
        with open(path, encoding='utf-8') as handle:
            return handle.read()

    def test_parking_layout_track_cannot_be_stretched_by_the_gallery(self):
        css = self._read('restaurant_parking.html')
        self.assertIn('grid-template-columns: minmax(0, 1fr);', css)
        self.assertIn('.layout > * { min-width: 0; }', css)

    def test_parking_gallery_scrolls_inside_itself(self):
        css = self._read('restaurant_parking.html')
        gallery = css.split('.gallery {', 1)[1].split('}', 1)[0]
        self.assertIn('overflow-x: auto', gallery)
        self.assertIn('min-width: 0', gallery)
        self.assertIn('max-width: 100%', gallery)

    def test_both_pages_never_scroll_the_body_sideways(self):
        for name in ('restaurant_parking.html', 'restaurant_detail.html'):
            css = self._read(name)
            body = css.split('body {', 1)[1].split('}', 1)[0]
            self.assertIn('overflow-x: hidden', body, name)
            self.assertIn('max-width: 100%', body, name)
