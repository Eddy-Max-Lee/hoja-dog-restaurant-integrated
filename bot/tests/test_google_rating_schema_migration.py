import importlib.util
from pathlib import Path

from psycopg2 import sql


SCRIPT = Path(__file__).parents[1] / "scripts" / "migrate_google_rating_schema.py"
spec = importlib.util.spec_from_file_location("rating_migration", SCRIPT)
rating_migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rating_migration)


class FakeCursor:
    def __init__(self, rows):
        self.rows = list(rows)
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, statement, params=None):
        self.calls.append((str(statement), params))

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, rows):
        self.cursor_obj = FakeCursor(rows)

    def cursor(self):
        return self.cursor_obj


def test_numeric_sql_predicate_accepts_only_rating_numbers():
    assert rating_migration.NUMERIC_RATING_PATTERN == r"^[+]?(?:\d+(?:\.\d+)?|\.\d+)$"


def test_discovers_only_returned_text_rating_tables():
    conn = FakeConnection([("p_a",), ("p_b",)])
    assert rating_migration.discover_text_rating_tables(conn) == ["p_a", "p_b"]
    statement, params = conn.cursor_obj.calls[0]
    assert "column_name='google_rating'" in statement
    assert "data_type='text'" in statement
    assert params is None


def test_build_conversion_sql_uses_identifier_and_nulls_invalid_text():
    statement = rating_migration.build_conversion_sql("p_example")
    rendered = str(statement)
    assert isinstance(statement, sql.Composed)
    assert "p_example" in rendered
    assert "DOUBLE PRECISION" in rendered
    assert "ELSE NULL" in rendered


def test_reverse_sql_casts_numeric_rating_to_text():
    statement = rating_migration.build_reverse_sql("p_example")
    rendered = str(statement)
    assert isinstance(statement, sql.Composed)
    assert "p_example" in rendered
    assert "TYPE TEXT" in rendered
    assert "google_rating::TEXT" in rendered
