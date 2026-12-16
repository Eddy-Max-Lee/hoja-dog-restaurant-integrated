import os
from pathlib import Path

import pytest

from hoja_place_core import schema


MIGRATION_PATH = Path("src/hoja_place_core/migrations/0001_normalized_places.sql")
PRIVATE_METADATA_MIGRATION_PATH = Path(
    "src/hoja_place_core/migrations/0002_notebook_private_metadata.sql"
)


def _is_empty_dedicated_test_database(database_name, public_tables):
    return database_name.startswith("hoja_place_test_") and not public_tables


def test_empty_dedicated_postgres_database_guard_rejects_non_test_or_nonempty_databases():
    assert _is_empty_dedicated_test_database("hoja_place_test_schema", []) is True
    assert _is_empty_dedicated_test_database("hoja", []) is False
    assert _is_empty_dedicated_test_database("hoja_place_test_schema", ["existing_table"]) is False


def test_normalized_schema_declares_required_tables_constraints_and_indexes():
    sql = MIGRATION_PATH.read_text()

    required_table_columns = {
        "hoja_schema_versions": {"component", "version", "updated_at"},
        "hoja_places": {
            "place_id", "place_type", "classification_status", "display_name",
            "normalized_name", "formatted_address", "normalized_address", "latitude",
            "longitude", "phone", "website_url", "timezone", "business_status",
            "canonical_data_json", "merged_into_place_id", "created_at", "updated_at",
        },
        "hoja_place_sources": {
            "source_id", "place_id", "provider", "provider_place_id", "original_url",
            "normalized_url", "normalized_source_url_hash", "source_author", "source_summary",
            "source_payload", "fetched_at", "expires_at", "created_at",
        },
        "hoja_notebook_places": {
            "notebook_place_id", "notebook_id", "place_id", "added_by_user_id", "user_note",
            "visit_status", "sort_order", "created_at", "updated_at",
        },
        "hoja_notebook_place_sources": {"notebook_place_id", "source_id", "created_at"},
        "hoja_place_classifications": {
            "classification_id", "place_id", "place_type", "confidence", "evidence_json",
            "classification_source", "corrected_by_user_id", "classifier_version", "created_at",
        },
        "hoja_restaurant_details": {
            "place_id", "recommended_dishes_json", "reservation_url", "booking_url", "detail_json",
            "updated_at",
        },
        "hoja_hotel_details": {
            "place_id", "price_level", "price_range_json", "parking_options_json",
            "accessibility_options_json", "allows_dogs", "detail_json", "updated_at",
        },
        "hoja_attraction_details": {
            "place_id", "price_level", "price_range_json", "parking_options_json",
            "accessibility_options_json", "good_for_children", "restroom", "detail_json", "updated_at",
        },
        "hoja_place_imports": {
            "import_id", "idempotency_key", "notebook_id", "actor_user_id", "source_url_hash",
            "place_id", "status", "duplicate_scope", "api_calls_made", "error_code", "created_at",
            "updated_at",
        },
        "hoja_place_merge_audit": {
            "audit_id", "source_place_id", "target_place_id", "action", "actor_user_id",
            "snapshot_json", "created_at",
        },
        "hoja_place_tags": {"notebook_place_id", "tag_name", "created_at"},
        "hoja_place_provider_cache": {
            "place_id", "cache_kind", "provider", "payload_json", "fetched_at", "expires_at",
        },
        "hoja_legacy_place_map": {
            "legacy_table_name", "legacy_row_id", "place_id", "checksum", "migrated_at",
        },
    }
    for table, columns in required_table_columns.items():
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql
        table_sql = sql.split(f"CREATE TABLE IF NOT EXISTS {table}", 1)[1].split(");", 1)[0]
        for column in columns:
            assert column in table_sql

    assert "CHECK (place_type IN ('restaurant','attraction','hotel','unknown'))" in sql
    assert "canonical_data_json JSONB NOT NULL DEFAULT '{}'::jsonb" in sql
    assert "merged_into_place_id UUID REFERENCES hoja_places(place_id)" in sql
    assert "UNIQUE (notebook_id, place_id)" in sql
    assert "PRIMARY KEY (notebook_place_id, source_id)" in sql
    assert "confidence >= 0 AND confidence <= 1" in sql
    assert "CHECK (action IN ('merge','split','restore'))" in sql
    assert "idempotency_key TEXT NOT NULL UNIQUE" in sql
    assert "expires_at TIMESTAMPTZ NOT NULL" in sql
    assert "PRIMARY KEY (legacy_table_name, legacy_row_id)" in sql
    assert "PRIMARY KEY (notebook_place_id, tag_name)" in sql
    assert "PRIMARY KEY (place_id, cache_kind, provider)" in sql

    assert "CREATE UNIQUE INDEX IF NOT EXISTS hoja_place_sources_url_uq" in sql
    assert "ON hoja_place_sources(provider, normalized_source_url_hash)" in sql
    assert "WHERE normalized_source_url_hash IS NOT NULL" in sql
    assert "CREATE UNIQUE INDEX IF NOT EXISTS hoja_place_sources_provider_id_uq" in sql
    assert "WHERE provider_place_id IS NOT NULL AND provider_place_id <> ''" in sql
    for index in (
        "hoja_place_sources_place_idx",
        "hoja_notebook_places_place_idx",
        "hoja_classifications_place_idx",
    ):
        assert f"CREATE INDEX IF NOT EXISTS {index}" in sql
    assert "hoja_notebook_places_notebook_idx" not in sql

    assert "storage_version" not in sql


def test_private_metadata_is_added_only_to_notebook_relationship():
    sql = PRIVATE_METADATA_MIGRATION_PATH.read_text()

    assert "ALTER TABLE hoja_notebook_places" in sql
    assert "private_metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb" in sql
    assert "ALTER TABLE hoja_places" not in sql


class FakeCursor:
    def __init__(self, installed_version=0, notebook_present=True, fail_on_sql=None):
        self.executed = []
        self.installed_version = installed_version
        self.notebook_present = notebook_present
        self.fail_on_sql = fail_on_sql
        self._last_result = None

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if self.fail_on_sql and self.fail_on_sql in sql:
            raise RuntimeError("migration failed")
        if "SELECT version FROM hoja_schema_versions" in sql:
            self._last_result = (
                (self.installed_version,) if self.installed_version else None
            )
        if "SELECT to_regclass('public.hoja_notebooks')" in sql:
            self._last_result = ("hoja_notebooks",) if self.notebook_present else (None,)

    def fetchone(self):
        return self._last_result

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False


class FakeConnection:
    def __init__(
        self,
        installed_version=0,
        notebook_present=True,
        fail_on_sql=None,
        autocommit=False,
        transaction_status=None,
    ):
        self.autocommit = autocommit
        self.transaction_status = (
            schema.psycopg2.extensions.TRANSACTION_STATUS_IDLE
            if transaction_status is None
            else transaction_status
        )
        self.cursor_instance = FakeCursor(installed_version, notebook_present, fail_on_sql)
        self.commit_count = 0
        self.rollback_count = 0
        self.closed = False

    def cursor(self):
        return self.cursor_instance

    def get_transaction_status(self):
        return self.transaction_status

    def commit(self):
        self.commit_count += 1

    def rollback(self):
        self.rollback_count += 1

    def close(self):
        self.closed = True


def _resources(*names):
    class Resource:
        def __init__(self, name):
            self.name = name

        def read_text(self):
            return f"-- {self.name}"

    class Resources:
        def iterdir(self):
            return [Resource(name) for name in names]

    return Resources()


def _migration_sql(conn):
    return [
        statement[0]
        for statement in conn.cursor_instance.executed
        if statement[0].startswith("-- ")
    ]


def _version_params(conn):
    return [
        statement[1]
        for statement in conn.cursor_instance.executed
        if statement[1] and len(statement[1]) == 2 and statement[1][0] == "hoja_place_core"
    ]


def test_migrate_fresh_database_locks_bootstraps_and_records_sorted_versions(monkeypatch):
    monkeypatch.setattr(
        schema,
        "files",
        lambda package: _resources("0010_last.sql", "README.md", "0002_next.sql"),
    )
    conn = FakeConnection()

    schema.migrate(conn)

    statements = conn.cursor_instance.executed
    assert statements[0] == ("SELECT pg_advisory_xact_lock(%s)", (schema.LOCK_ID,))
    assert "CREATE TABLE IF NOT EXISTS hoja_schema_versions" in statements[1][0]
    assert "SELECT to_regclass('public.hoja_notebooks')" in statements[2][0]
    assert "SELECT version FROM hoja_schema_versions" in statements[3][0]
    assert _migration_sql(conn) == ["-- 0002_next.sql", "-- 0010_last.sql"]
    assert _version_params(conn) == [
        ("hoja_place_core", 2),
        ("hoja_place_core", 10),
    ]
    assert conn.commit_count == 1
    assert conn.rollback_count == 0


def test_migrate_repeated_database_executes_no_migration_sql(monkeypatch):
    monkeypatch.setattr(schema, "files", lambda package: _resources("0001_first.sql", "0002_next.sql"))
    conn = FakeConnection(installed_version=2)

    schema.migrate(conn)

    assert _migration_sql(conn) == []
    assert _version_params(conn) == []
    assert conn.commit_count == 1


def test_migrate_upgrade_executes_only_versions_newer_than_installed(monkeypatch):
    monkeypatch.setattr(
        schema,
        "files",
        lambda package: _resources("0003_new.sql", "0001_first.sql", "0002_current.sql"),
    )
    conn = FakeConnection(installed_version=2)

    schema.migrate(conn)

    assert _migration_sql(conn) == ["-- 0003_new.sql"]
    assert _version_params(conn) == [("hoja_place_core", 3)]


def test_migrate_rejects_a_newer_installed_schema_package(monkeypatch):
    monkeypatch.setattr(schema, "files", lambda package: _resources("0001_first.sql", "0002_current.sql"))
    conn = FakeConnection(installed_version=3)

    with pytest.raises(RuntimeError, match="newer than the packaged migrations"):
        schema.migrate(conn)

    assert _migration_sql(conn) == []
    assert conn.commit_count == 0
    assert conn.rollback_count == 1


def test_migrate_rejects_autocommit_before_executing_any_sql(monkeypatch):
    monkeypatch.setattr(schema, "files", lambda package: _resources("0001_first.sql"))
    conn = FakeConnection(autocommit=True)

    with pytest.raises(ValueError, match="autocommit"):
        schema.migrate(conn)

    assert conn.cursor_instance.executed == []
    assert conn.commit_count == 0
    assert conn.rollback_count == 0


def test_migrate_rejects_an_already_active_transaction_before_executing_any_sql(monkeypatch):
    monkeypatch.setattr(schema, "files", lambda package: _resources("0001_first.sql"))
    conn = FakeConnection(
        transaction_status=schema.psycopg2.extensions.TRANSACTION_STATUS_INTRANS,
    )

    with pytest.raises(ValueError, match="idle connection"):
        schema.migrate(conn)

    assert conn.cursor_instance.executed == []
    assert conn.commit_count == 0
    assert conn.rollback_count == 0


def test_migrate_rejects_a_missing_notebook_registry_before_migration_sql(monkeypatch):
    monkeypatch.setattr(schema, "files", lambda package: _resources("0001_first.sql"))
    conn = FakeConnection(notebook_present=False)

    with pytest.raises(RuntimeError, match="hoja_notebooks must be migrated first"):
        schema.migrate(conn)

    assert any(
        "SELECT to_regclass('public.hoja_notebooks')" in statement[0]
        for statement in conn.cursor_instance.executed
    )
    assert _migration_sql(conn) == []
    assert conn.commit_count == 0
    assert conn.rollback_count == 1


@pytest.mark.parametrize("name", ["001_first.sql", "0001-first.sql", "0001_UPPER.sql"])
def test_migrate_rejects_malformed_sql_migration_resources_before_executing_them(monkeypatch, name):
    monkeypatch.setattr(schema, "files", lambda package: _resources(name))
    conn = FakeConnection()

    with pytest.raises(ValueError, match="invalid migration resource name"):
        schema.migrate(conn)

    assert _migration_sql(conn) == []
    assert conn.commit_count == 0
    assert conn.rollback_count == 1


def test_migrate_rejects_duplicate_migration_versions_before_executing_them(monkeypatch):
    monkeypatch.setattr(
        schema,
        "files",
        lambda package: _resources("0001_first.sql", "0001_second.sql"),
    )
    conn = FakeConnection()

    with pytest.raises(ValueError, match="duplicate migration version"):
        schema.migrate(conn)

    assert _migration_sql(conn) == []
    assert conn.commit_count == 0
    assert conn.rollback_count == 1


def test_migrate_rolls_back_and_does_not_commit_when_a_migration_fails(monkeypatch):
    monkeypatch.setattr(schema, "files", lambda package: _resources("0001_failing.sql"))
    conn = FakeConnection(fail_on_sql="0001_failing")

    with pytest.raises(RuntimeError, match="migration failed"):
        schema.migrate(conn)

    assert conn.commit_count == 0
    assert conn.rollback_count == 1


def test_main_passes_postgres_environment_kwargs_and_closes(monkeypatch):
    conn = FakeConnection()
    calls = []
    connection_kwargs = []

    monkeypatch.setattr(schema, "migrate", lambda connection: calls.append(connection))
    monkeypatch.setattr(
        schema.psycopg2,
        "connect",
        lambda **kwargs: connection_kwargs.append(kwargs) or conn,
    )
    monkeypatch.setenv("POSTGRES_DB", "test-db")
    monkeypatch.setenv("POSTGRES_USER", "test-user")
    monkeypatch.setenv("POSTGRES_PASSWORD", "test-password")
    monkeypatch.setenv("POSTGRES_HOST", "test-host")
    monkeypatch.setenv("POSTGRES_PORT", "6543")

    assert schema.main() == 0
    assert calls == [conn]
    assert connection_kwargs == [{
        "dbname": "test-db",
        "user": "test-user",
        "password": "test-password",
        "host": "test-host",
        "port": 6543,
    }]
    assert conn.closed is True


def test_main_closes_connection_when_migration_raises(monkeypatch):
    conn = FakeConnection()

    monkeypatch.setattr(schema.psycopg2, "connect", lambda **kwargs: conn)
    monkeypatch.setattr(schema, "migrate", lambda connection: (_ for _ in ()).throw(RuntimeError("boom")))

    with pytest.raises(RuntimeError, match="boom"):
        schema.main()

    assert conn.closed is True


def _public_database_snapshot(conn):
    with conn.cursor() as cursor:
        cursor.execute("SELECT current_database()")
        database_name = cursor.fetchone()[0]
        cursor.execute(
            """SELECT table_name
               FROM information_schema.tables
               WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"""
        )
        public_tables = {row[0] for row in cursor.fetchall()}
    return database_name, public_tables


def _require_empty_dedicated_test_database(conn):
    database_name, public_tables = _public_database_snapshot(conn)
    conn.rollback()
    if not _is_empty_dedicated_test_database(database_name, public_tables):
        pytest.skip(
            "HOJA_TEST_DATABASE_URL must target an empty database named hoja_place_test_* "
            f"(got {database_name!r} with {len(public_tables)} public tables)"
        )


def _require_test_owned_cleanup_database(conn, created_tables):
    database_name, public_tables = _public_database_snapshot(conn)
    conn.rollback()
    if not (
        database_name.startswith("hoja_place_test_")
        and public_tables.issubset(created_tables)
    ):
        pytest.skip(
            "refusing integration cleanup outside test-owned hoja_place_test_* tables "
            f"(got {database_name!r} with {sorted(public_tables)!r})"
        )


@pytest.mark.skipif(
    not os.getenv("HOJA_TEST_DATABASE_URL"),
    reason="set HOJA_TEST_DATABASE_URL to run PostgreSQL migration integration coverage",
)
def test_migrate_postgres_fresh_repeat_and_physical_rollback(monkeypatch):
    """Exercise commits only against an explicitly supplied empty test database."""
    import psycopg2

    conn = psycopg2.connect(os.environ["HOJA_TEST_DATABASE_URL"])
    tables = [
        "hoja_legacy_place_map", "hoja_place_provider_cache", "hoja_place_tags",
        "hoja_place_merge_audit", "hoja_place_imports", "hoja_attraction_details",
        "hoja_hotel_details", "hoja_restaurant_details", "hoja_place_classifications",
        "hoja_notebook_place_sources", "hoja_notebook_places", "hoja_place_sources",
        "hoja_places", "hoja_schema_versions", "hoja_migration_rollback_probe",
        "hoja_notebooks",
    ]
    created_tables = set(tables)
    should_cleanup = False
    try:
        _require_empty_dedicated_test_database(conn)
        with conn.cursor() as cursor:
            cursor.execute("CREATE TABLE public.hoja_notebooks (notebook_id TEXT PRIMARY KEY)")
        conn.commit()
        should_cleanup = True

        schema.migrate(conn)
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT version FROM public.hoja_schema_versions WHERE component = %s",
                ("hoja_place_core",),
            )
            assert cursor.fetchone() == (1,)
        conn.rollback()

        schema.migrate(conn)
        with conn.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM public.hoja_schema_versions")
            assert cursor.fetchone() == (1,)
        conn.rollback()

        _require_test_owned_cleanup_database(conn, created_tables)
        with conn.cursor() as cursor:
            for table in tables[:-2]:
                cursor.execute(f"DROP TABLE IF EXISTS public.{table} CASCADE")
        conn.commit()

        class FailingResource:
            name = "0001_rollback_probe.sql"

            @staticmethod
            def read_text():
                return "CREATE TABLE hoja_migration_rollback_probe (id INTEGER); SELECT 1 / 0;"

        class Resources:
            @staticmethod
            def iterdir():
                return [FailingResource()]

        monkeypatch.setattr(schema, "files", lambda package: Resources())
        _require_test_owned_cleanup_database(conn, created_tables)
        with pytest.raises(psycopg2.errors.DivisionByZero):
            schema.migrate(conn)
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT to_regclass('public.hoja_schema_versions'), "
                "to_regclass('public.hoja_migration_rollback_probe')"
            )
            assert cursor.fetchone() == (None, None)
    finally:
        conn.rollback()
        try:
            if should_cleanup:
                _require_test_owned_cleanup_database(conn, created_tables)
                with conn.cursor() as cursor:
                    for table in tables:
                        cursor.execute(f"DROP TABLE IF EXISTS public.{table} CASCADE")
                conn.commit()
        finally:
            conn.close()
