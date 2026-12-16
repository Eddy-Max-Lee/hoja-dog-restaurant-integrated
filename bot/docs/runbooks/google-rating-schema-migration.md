# Google rating schema migration

Deploy the recorder code that writes nullable numeric ratings before applying this migration.

## Preflight

```bash
cd /code/hoja-ai-restaurant-recorder
set -a
source /etc/default/hoja_recorder
set +a
PYTHONPATH=src python3 scripts/migrate_google_rating_schema.py
```

The command must end with `mode=dry-run changed=0`. Record every listed table and its `invalid_to_null` count.

## Apply

```bash
PYTHONPATH=src python3 scripts/migrate_google_rating_schema.py --apply
```

The conversion runs in one transaction, verifies every row count and resulting column type, and commits only after all tables pass.

## Verify

```bash
PYTHONPATH=src python3 scripts/migrate_google_rating_schema.py
```

Expected after apply: `text_rating_tables=0`.

## Roll back

Use exactly the table list recorded by preflight. Do not add tables that were already numeric before this migration.

```bash
PYTHONPATH=src python3 scripts/migrate_google_rating_schema.py --reverse \
  --tables 'TABLE_1,TABLE_2'
```

After rollback, restart the recorder version that writes text ratings. Reverse conversion preserves numeric values as text; invalid legacy values converted to `NULL` cannot be reconstructed automatically.
