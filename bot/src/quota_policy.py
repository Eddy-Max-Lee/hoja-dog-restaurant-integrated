"""Persist first use independently of notebook changes and daily counters."""
from psycopg2 import sql

NEW_USER_GRACE_HOURS = 48

# Only application-owned, fixed identifiers are interpolated into SQL.
_HISTORY = (
    ('hoja_notebooks', 'owner_user_id', "notebook_type = 'personal'"),
    ('hoja_user_preferences', 'line_user_id', 'TRUE'),
    ('hoja_message_audit_logs', 'actor_line_user_id', "direction = 'inbound'"),
    ('hoja_daily_quota_usage', 'line_user_id', 'TRUE'),
)


def is_new_user_unlimited(conn, line_user_id):
    """Seed first use once from the earliest history, then use a rolling 48h window."""
    with conn.cursor() as cur:
        cur.execute('''CREATE TABLE IF NOT EXISTS hoja_user_quota_profiles (
            line_user_id TEXT PRIMARY KEY,
            first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )''')
        cur.execute('SELECT first_seen_at FROM hoja_user_quota_profiles WHERE line_user_id=%s', (line_user_id,))
        existing = cur.fetchone()
        if not existing:
            history = []
            for table, user_column, condition in _HISTORY:
                cur.execute('SELECT to_regclass(%s)', (table,))
                if not cur.fetchone()[0]:
                    continue
                cur.execute(sql.SQL('SELECT MIN(created_at) FROM {} WHERE {}=%s AND ').format(
                    sql.Identifier(table), sql.Identifier(user_column)) + sql.SQL(condition), (line_user_id,))
                timestamp = cur.fetchone()[0]
                if timestamp is not None:
                    history.append(timestamp)
            cur.execute('''INSERT INTO hoja_user_quota_profiles(line_user_id, first_seen_at)
                VALUES (%s, COALESCE(%s::timestamptz, NOW()))
                ON CONFLICT(line_user_id) DO NOTHING''', (line_user_id, min(history) if history else None))
        cur.execute('''SELECT first_seen_at <= NOW()
            AND NOW() < first_seen_at + (%s * INTERVAL '1 hour')
            FROM hoja_user_quota_profiles WHERE line_user_id=%s''', (NEW_USER_GRACE_HOURS, line_user_id))
        unlimited = bool(cur.fetchone()[0])
    conn.commit()
    return unlimited


def is_platinum_member(conn, line_user_id):
    """Return whether the user's persisted membership grants unlimited quota."""
    with conn.cursor() as cur:
        cur.execute('''SELECT membership_tier = 'platinum'
            FROM hoja_user_quota_profiles WHERE line_user_id=%s''', (line_user_id,))
        row = cur.fetchone()
    return bool(row and row[0])
