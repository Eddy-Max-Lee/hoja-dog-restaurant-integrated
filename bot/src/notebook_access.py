"""Shared, deny-by-default notebook authorization for Web and Recorder.

Reads never grant membership. A group id supplied by a browser is not evidence.
Only verified LINE events/API results may populate group membership/grants.
Schema installation is an explicit deployment step, not part of authorization.
"""
import re

from psycopg2.extras import RealDictCursor

LINE_GROUP_ID = re.compile(r'^C[0-9a-f]{32}$', re.I)

# Alias n is intentional: use the same predicate in all list and resolve queries.
ACCESS_PREDICATE = """(
 (n.notebook_type = 'personal' AND n.owner_user_id = %(user_id)s)
 OR (n.notebook_type = 'group' AND EXISTS (
   SELECT 1 FROM hoja_notebook_members m
   WHERE m.notebook_id = n.notebook_id AND m.line_user_id = %(user_id)s
 ))
) AND NOT EXISTS (
 SELECT 1 FROM hoja_notebook_hidden h
 WHERE h.notebook_id = n.notebook_id AND h.line_user_id = %(user_id)s
)"""


def resolve_notebook(conn, user_id, notebook_id):
    if not user_id or not notebook_id:
        return None
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute('SELECT n.notebook_id, n.notebook_name, n.notebook_type, n.owner_user_id, n.owner_group_id, n.source_table_name, n.storage_version FROM hoja_notebooks n WHERE n.notebook_id = %(notebook_id)s AND ' + ACCESS_PREDICATE,
                    {'user_id': user_id, 'notebook_id': notebook_id})
        return cur.fetchone()


def list_notebooks(conn, user_id):
    if not user_id:
        return []
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute('SELECT n.* FROM hoja_notebooks n WHERE ' + ACCESS_PREDICATE +
                    " ORDER BY CASE WHEN n.notebook_type = 'personal' THEN 0 ELSE 1 END, n.notebook_name, n.notebook_id",
                    {'user_id': user_id})
        return cur.fetchall()


def require_access(conn, user_id, notebook_id, *, trusted_group_id=''):
    # trusted_group_id is exclusively from a signature-verified webhook/internal job.
    if trusted_group_id and LINE_GROUP_ID.fullmatch(trusted_group_id):
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM hoja_notebooks WHERE notebook_id=%s AND notebook_type='group' AND owner_group_id=%s",
                        (notebook_id, trusted_group_id))
            row = cur.fetchone()
            if row:
                return row
        raise PermissionError('Notebook access denied')
    elif trusted_group_id:
        raise PermissionError('Notebook access denied')
    row = resolve_notebook(conn, user_id, notebook_id)
    if not row:
        print(f'[notebook-access] denied actor={user_id} notebook={notebook_id}', flush=True)
        raise PermissionError('Notebook access denied')
    return row


def install_schema(conn):
    with conn.cursor() as cur:
        # Older deployments created these application tables lazily.
        cur.execute("""CREATE TABLE IF NOT EXISTS hoja_notebook_members (
            id BIGSERIAL PRIMARY KEY, notebook_id TEXT NOT NULL, line_user_id TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(), UNIQUE(notebook_id,line_user_id))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS hoja_notebook_hidden (
            id BIGSERIAL PRIMARY KEY, notebook_id TEXT NOT NULL, line_user_id TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(), UNIQUE(notebook_id,line_user_id))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS hoja_current_notebooks (
            owner_key TEXT PRIMARY KEY, notebook_id TEXT NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
        cur.execute("""CREATE TABLE IF NOT EXISTS hoja_verified_group_members (
            group_id TEXT NOT NULL, line_user_id TEXT NOT NULL,
            active BOOLEAN NOT NULL DEFAULT TRUE, verified_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY(group_id,line_user_id))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS hoja_notebook_access_audit (
            id BIGSERIAL PRIMARY KEY, notebook_id TEXT NOT NULL,
            line_user_id TEXT NOT NULL, reason TEXT NOT NULL, group_id TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
    conn.commit()


def grant_member(conn, notebook_id, user_id, reason, group_id=''):
    if not notebook_id or not user_id:
        return
    if reason not in {'share_link', 'bot_join', 'group_notebook_set', 'member_joined'}:
        raise ValueError('Invalid notebook grant reason')
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM hoja_notebooks WHERE notebook_id=%s AND notebook_type='group'", (notebook_id,))
        if not cur.fetchone():
            raise PermissionError('Notebook access denied')
        cur.execute("""INSERT INTO hoja_notebook_members(notebook_id,line_user_id)
                       VALUES (%s,%s) ON CONFLICT(notebook_id,line_user_id) DO NOTHING RETURNING notebook_id""",
                    (notebook_id,user_id))
        if cur.fetchone():
            cur.execute("INSERT INTO hoja_notebook_access_audit(notebook_id,line_user_id,reason,group_id) VALUES (%s,%s,%s,%s)",
                        (notebook_id,user_id,reason,group_id or None))


def observe_group_member(conn, group_id, user_id, *, active=True):
    if not LINE_GROUP_ID.fullmatch(group_id or '') or not user_id:
        return
    with conn.cursor() as cur:
        cur.execute("""INSERT INTO hoja_verified_group_members(group_id,line_user_id,active)
            VALUES (%s,%s,%s) ON CONFLICT(group_id,line_user_id) DO UPDATE
            SET active=EXCLUDED.active, verified_at=now()""", (group_id,user_id,active))


def verify_group_member(api, group_id, user_id):
    if not LINE_GROUP_ID.fullmatch(group_id or '') or not user_id:
        return False
    try:
        member = api.get_group_member_profile(group_id, user_id, timeout=5)
        return str(getattr(member, 'user_id', '') or '') == user_id
    except Exception:
        return False


def sync_group_notebook(conn, api, group_id, notebook_id, reason, *, joined_ids=None):
    """Grant only enumerated or individually verified members of this exact group.

    A memberJoined event supplies trusted IDs. Otherwise enumerate when supported;
    when unavailable, revalidate known members individually, never assume a roster.
    """
    if not LINE_GROUP_ID.fullmatch(group_id or ''):
        raise PermissionError('Invalid LINE group')
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM hoja_notebooks WHERE notebook_id=%s AND notebook_type='group' AND owner_group_id=%s",
                    (notebook_id,group_id))
        if not cur.fetchone():
            raise PermissionError('Notebook does not belong to group')
    if joined_ids is not None:
        member_ids = set(joined_ids)
    else:
        member_ids = set()
        try:
            start = None
            while True:
                page = api.get_group_member_ids(group_id, start=start, timeout=5)
                member_ids.update(page.member_ids or [])
                start = page.next
                if not start:
                    break
        except Exception:
            # A failed later page must not retain an incomplete roster as proof.
            with conn.cursor() as cur:
                cur.execute('''SELECT candidates.line_user_id FROM (
                    SELECT line_user_id FROM hoja_verified_group_members WHERE group_id=%s AND active=TRUE
                    UNION
                    SELECT m.line_user_id FROM hoja_notebook_members m
                    JOIN hoja_notebooks n ON n.notebook_id=m.notebook_id
                    WHERE n.notebook_type='group' AND n.owner_group_id=%s
                ) candidates WHERE NOT EXISTS (
                    SELECT 1 FROM hoja_verified_group_members departed
                    WHERE departed.group_id=%s AND departed.line_user_id=candidates.line_user_id
                      AND departed.active=FALSE
                )''', (group_id,group_id,group_id))
                known = [row[0] for row in cur.fetchall()]
            member_ids = {user for user in known if verify_group_member(api,group_id,user)}
            print(f'[notebook-access] roster fallback group={group_id} verified_count={len(member_ids)}', flush=True)
    for user_id in member_ids:
        observe_group_member(conn, group_id, user_id)
        grant_member(conn, notebook_id, user_id, reason, group_id)
    return len(member_ids)
