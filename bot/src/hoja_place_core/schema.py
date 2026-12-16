"""Versioned schema migrations for the shared place core."""

from importlib.resources import files
import os
from env_loader import required_secret
import re

import psycopg2


LOCK_ID = 684_612_021
_COMPONENT = "hoja_place_core"
_MIGRATION_NAME_RE = re.compile(r"^([0-9]{4})_[a-z0-9_]+\.sql$")
_VERSION_TABLE_SQL = """CREATE TABLE IF NOT EXISTS hoja_schema_versions (
    component TEXT PRIMARY KEY,
    version INTEGER NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)"""


def migrate(conn) -> None:
    """Apply migrations using an idle transaction owned entirely by this function.

    The caller must supply an idle, non-autocommit connection. The existing
    ``public.hoja_notebooks`` registry is an external prerequisite and must be
    migrated before this normalized place schema can be applied.
    """
    if getattr(conn, "autocommit", False):
        raise ValueError("migrate() requires autocommit=False to retain the migration transaction lock")
    get_transaction_status = getattr(conn, "get_transaction_status", None)
    if (
        get_transaction_status is not None
        and get_transaction_status() != psycopg2.extensions.TRANSACTION_STATUS_IDLE
    ):
        raise ValueError("migrate() requires an idle connection transaction")

    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
            cursor.execute(_VERSION_TABLE_SQL)
            cursor.execute("SELECT to_regclass('public.hoja_notebooks')")
            notebook_table = cursor.fetchone()
            if not notebook_table or notebook_table[0] is None:
                raise RuntimeError(
                    "hoja_notebooks must be migrated first before applying hoja_place_core migrations"
                )
            cursor.execute(
                "SELECT version FROM hoja_schema_versions WHERE component = %s",
                (_COMPONENT,),
            )
            row = cursor.fetchone()
            installed_version = int(row[0]) if row else 0
            resources = files("hoja_place_core.migrations")
            migration_resources = sorted(
                (item for item in resources.iterdir() if item.name.endswith(".sql")),
                key=lambda item: item.name,
            )
            migrations = []
            versions = set()
            for resource in migration_resources:
                match = _MIGRATION_NAME_RE.fullmatch(resource.name)
                if not match:
                    raise ValueError(f"invalid migration resource name: {resource.name}")
                version = int(match.group(1))
                if version in versions:
                    raise ValueError(f"duplicate migration version: {version}")
                versions.add(version)
                migrations.append((version, resource))

            highest_packaged_version = max(versions, default=0)
            if installed_version > highest_packaged_version:
                raise RuntimeError(
                    "installed hoja_place_core schema version "
                    f"{installed_version} is newer than the packaged migrations "
                    f"({highest_packaged_version}); refusing downgrade"
                )
            current_version = installed_version
            for version, migration in migrations:
                if version <= current_version:
                    continue
                cursor.execute(migration.read_text())
                cursor.execute(
                    """INSERT INTO hoja_schema_versions(component, version, updated_at)
                       VALUES (%s, %s, NOW())
                       ON CONFLICT (component) DO UPDATE
                       SET version = GREATEST(hoja_schema_versions.version, EXCLUDED.version),
                           updated_at = NOW()""",
                    (_COMPONENT, version),
                )
                current_version = version
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def main() -> int:
    """Connect using the standard PostgreSQL environment and run migrations."""
    conn = psycopg2.connect(
        dbname=os.getenv("POSTGRES_DB", "hoja"),
        user=os.getenv("POSTGRES_USER", "postgres"),
        password=required_secret("POSTGRES_PASSWORD"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
    )
    try:
        migrate(conn)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through the module entry point
    raise SystemExit(main())
