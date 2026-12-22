-- Existing users become permanent platinum members. Run once before deploying
-- the application code that reads membership_tier.
BEGIN;

CREATE TABLE IF NOT EXISTS hoja_user_quota_profiles (
    line_user_id TEXT PRIMARY KEY,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE hoja_user_quota_profiles
    ADD COLUMN IF NOT EXISTS membership_tier TEXT NOT NULL DEFAULT 'standard';

CREATE TEMP TABLE hoja_platinum_migration_users (
    line_user_id TEXT PRIMARY KEY
) ON COMMIT DROP;

-- A personal notebook is the canonical Hoja user record.
INSERT INTO hoja_platinum_migration_users(line_user_id)
SELECT DISTINCT owner_user_id
FROM hoja_notebooks
WHERE notebook_type = 'personal'
  AND owner_user_id ~ '^U[0-9a-fA-F]{32}$'
ON CONFLICT DO NOTHING;

-- Include users with recorded usage/activity even if they no longer have a
-- personal notebook. These tables may not exist on older installs.
DO $$
DECLARE
    source_table TEXT;
    source_column TEXT;
BEGIN
    FOREACH source_table IN ARRAY ARRAY[
        'hoja_user_preferences',
        'hoja_message_audit_logs',
        'hoja_daily_quota_usage'
    ] LOOP
        IF to_regclass(source_table) IS NULL THEN
            CONTINUE;
        END IF;
        source_column := CASE source_table
            WHEN 'hoja_message_audit_logs' THEN 'actor_line_user_id'
            ELSE 'line_user_id'
        END;
        EXECUTE format(
            'INSERT INTO hoja_platinum_migration_users(line_user_id) '
            'SELECT DISTINCT %I FROM %I WHERE %I ~ %L ON CONFLICT DO NOTHING',
            source_column, source_table, source_column, '^U[0-9a-fA-F]{32}$'
        );
    END LOOP;
END $$;

INSERT INTO hoja_user_quota_profiles(line_user_id, first_seen_at, membership_tier)
SELECT line_user_id, NOW(), 'platinum'
FROM hoja_platinum_migration_users
ON CONFLICT (line_user_id) DO UPDATE
SET membership_tier = 'platinum';

COMMIT;
