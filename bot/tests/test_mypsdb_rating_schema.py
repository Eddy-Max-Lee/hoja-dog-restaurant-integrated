import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

import mypsdb


class FakeCursor:
    def __init__(self):
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, statement, params=None):
        self.calls.append((str(statement), params))


class FakeConnection:
    def __init__(self):
        self.cursor_obj = FakeCursor()
        self.commits = 0

    def cursor(self):
        return self.cursor_obj

    def commit(self):
        self.commits += 1


def _row(rating):
    return {
        "店家名稱": "測試餐廳",
        "店家地址": "台北市測試路1號",
        "評語": "好吃",
        "推薦餐點": "麵",
        "預約方式": "不知道",
        "地圖經度": "Unknown",
        "地圖緯度": "Unknown",
        "貼文連結": "https://www.instagram.com/reel/example/",
        "貼文作者": "author",
        "Google星等": rating,
    }


def _manager():
    manager = mypsdb.DatabaseManager.__new__(mypsdb.DatabaseManager)
    manager.user_id = "safe_table"
    manager.conn = FakeConnection()
    return manager


def test_new_table_schema_uses_double_precision():
    manager = _manager()
    manager.check_and_create_table()
    statements = "\n".join(statement for statement, _ in manager.conn.cursor_obj.calls)
    assert "google_rating DOUBLE PRECISION" in statements


def test_unknown_rating_is_inserted_as_null():
    manager = _manager()
    manager.insert_data_into_db(_row("不知道"))
    _statement, params = manager.conn.cursor_obj.calls[-1]
    assert params[13] is None


def test_numeric_rating_is_inserted_as_float():
    manager = _manager()
    manager.insert_data_into_db(_row("4.4"))
    _statement, params = manager.conn.cursor_obj.calls[-1]
    assert params[13] == 4.4


def test_missing_optional_caption_fields_does_not_break_manual_save():
    manager=_manager()
    row=_row('4.4')
    for key in ('推薦餐點','評語','預約方式','貼文作者'):
        row.pop(key)
    manager.insert_data_into_db(row)
    statement,params=manager.conn.cursor_obj.calls[-1]
    assert params[4] == '不知道'
    assert manager.conn.commits==1
