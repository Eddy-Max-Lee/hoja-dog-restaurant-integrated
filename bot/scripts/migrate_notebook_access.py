#!/usr/bin/env python3
"""Install additive notebook access tables and audit legacy selections.

Does not delete notebooks, memberships, or current selections, and never grants
legacy users membership based on guesses. Output contains IDs/counts, no tokens
or notebook content. Run with Recorder's src on PYTHONPATH.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from env_loader import load_env
from hoja_place_core.database import connect_from_environment
from notebook_access import ACCESS_PREDICATE, install_schema


def audit(conn):
    with conn.cursor() as cur:
        cur.execute("""SELECT c.owner_key, c.notebook_id FROM hoja_current_notebooks c
            WHERE c.owner_key LIKE 'user:%%' AND NOT EXISTS (
              SELECT 1 FROM hoja_notebooks n WHERE n.notebook_id=c.notebook_id
              AND """ + ACCESS_PREDICATE.replace('%(user_id)s', "substring(c.owner_key from 6)") + ") ORDER BY c.owner_key")
        invalid = [{'owner_key': r[0], 'notebook_id': r[1]} for r in cur.fetchall()]
        cur.execute("""SELECT count(*) FROM hoja_notebook_members m
            LEFT JOIN hoja_notebooks n USING(notebook_id) WHERE n.notebook_id IS NULL""")
        orphan_count = cur.fetchone()[0]
        cur.execute("""SELECT count(*) FROM hoja_notebook_members m WHERE NOT EXISTS (
            SELECT 1 FROM hoja_notebook_access_audit a WHERE a.notebook_id=m.notebook_id AND a.line_user_id=m.line_user_id)""")
        legacy_count = cur.fetchone()[0]
    return {'invalid_current_selections': invalid, 'orphan_membership_count': orphan_count,
            'legacy_memberships_without_grant_provenance': legacy_count,
            'action': 'audit_only_preserve_existing_memberships'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true', help='Install additive schema before auditing')
    args = parser.parse_args()
    load_env()
    conn = connect_from_environment()
    try:
        if args.install:
            install_schema(conn)
        print(json.dumps(audit(conn), ensure_ascii=False, indent=2))
    finally:
        conn.close()


if __name__ == '__main__':
    main()
