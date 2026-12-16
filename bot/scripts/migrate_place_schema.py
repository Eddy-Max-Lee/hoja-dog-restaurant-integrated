#!/usr/bin/env python3
"""Prepare Recorder-owned prerequisites and migrate the shared place schema."""

from hoja_place_core.database import connect_from_environment
from hoja_place_core.schema import migrate as migrate_place_core
from mypsdb import ensure_notebook_registry_table


def main() -> int:
    connection = connect_from_environment()
    try:
        # This prerequisite belongs to Recorder, not hoja_place_core. The
        # shared runner deliberately refuses to create application-owned tables.
        ensure_notebook_registry_table(connection)
        migrate_place_core(connection)
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
