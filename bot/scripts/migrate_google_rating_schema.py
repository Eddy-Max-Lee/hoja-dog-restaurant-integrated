#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
from contextlib import closing

import psycopg2
from psycopg2 import sql


NUMERIC_RATING_PATTERN = r"^[+]?(?:\d+(?:\.\d+)?|\.\d+)$"


def discover_text_rating_tables(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.columns
            WHERE table_schema='public'
              AND column_name='google_rating'
              AND data_type='text'
            ORDER BY table_name
            """
        )
        return [str(row[0]) for row in cur.fetchall()]


def build_conversion_sql(table_name):
    return sql.SQL(
        """
        ALTER TABLE {} ALTER COLUMN google_rating TYPE DOUBLE PRECISION
        USING CASE
            WHEN google_rating IS NULL OR BTRIM(google_rating) = '' THEN NULL
            WHEN BTRIM(google_rating) ~ %s THEN
                CASE
                    WHEN BTRIM(google_rating)::DOUBLE PRECISION BETWEEN 0 AND 5
                        THEN BTRIM(google_rating)::DOUBLE PRECISION
                    ELSE NULL
                END
            ELSE NULL
        END
        """
    ).format(sql.Identifier(table_name))


def build_reverse_sql(table_name):
    return sql.SQL(
        """
        ALTER TABLE {} ALTER COLUMN google_rating TYPE TEXT
        USING google_rating::TEXT
        """
    ).format(sql.Identifier(table_name))


def table_stats(conn, table_name):
    statement = sql.SQL(
        """
        SELECT
            COUNT(*),
            COUNT(*) FILTER (
                WHERE google_rating IS NOT NULL
                  AND BTRIM(google_rating) <> ''
                  AND CASE
                      WHEN BTRIM(google_rating) ~ %s
                          THEN BTRIM(google_rating)::DOUBLE PRECISION BETWEEN 0 AND 5
                      ELSE FALSE
                  END
            ),
            COUNT(*) FILTER (
                WHERE google_rating IS NOT NULL
                  AND BTRIM(google_rating) <> ''
                  AND NOT CASE
                      WHEN BTRIM(google_rating) ~ %s
                          THEN BTRIM(google_rating)::DOUBLE PRECISION BETWEEN 0 AND 5
                      ELSE FALSE
                  END
            )
        FROM {}
        """
    ).format(sql.Identifier(table_name))
    with conn.cursor() as cur:
        cur.execute(statement, (NUMERIC_RATING_PATTERN, NUMERIC_RATING_PATTERN))
        total, convertible, invalid = cur.fetchone()
    return {"rows": int(total), "convertible": int(convertible), "invalid_to_null": int(invalid)}


def column_type(conn, table_name):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT data_type
            FROM information_schema.columns
            WHERE table_schema='public' AND table_name=%s AND column_name='google_rating'
            """,
            (table_name,),
        )
        row = cur.fetchone()
    return str(row[0]) if row else ""


def connect_from_environment():
    return psycopg2.connect(
        dbname=os.getenv("POSTGRES_DB", "hoja"),
        user=os.getenv("POSTGRES_USER", "postgres"),
        password=os.getenv("POSTGRES_PASSWORD", "hoja"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
    )


def _parse_args():
    parser = argparse.ArgumentParser(description="Migrate restaurant google_rating columns")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="convert discovered text columns to double precision")
    mode.add_argument("--reverse", action="store_true", help="convert explicitly listed columns back to text")
    parser.add_argument("--tables", help="comma-separated table names; required with --reverse")
    return parser.parse_args()


def main():
    args = _parse_args()
    explicit_tables = [part.strip() for part in str(args.tables or "").split(",") if part.strip()]
    if args.reverse and not explicit_tables:
        raise SystemExit("--reverse requires --tables with the exact tables changed by --apply")

    with closing(connect_from_environment()) as conn:
        tables = explicit_tables or discover_text_rating_tables(conn)
        if not args.reverse:
            print(f"text_rating_tables={len(tables)}")
            for table_name in tables:
                stats = table_stats(conn, table_name)
                print(
                    f"table={table_name} rows={stats['rows']} convertible={stats['convertible']} "
                    f"invalid_to_null={stats['invalid_to_null']}"
                )
        if not args.apply and not args.reverse:
            conn.rollback()
            print("mode=dry-run changed=0")
            return

        before_rows = {}
        try:
            with conn.cursor() as cur:
                for table_name in tables:
                    cur.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table_name)))
                    before_rows[table_name] = int(cur.fetchone()[0])
                    if args.reverse:
                        cur.execute(build_reverse_sql(table_name))
                    else:
                        cur.execute(build_conversion_sql(table_name), (NUMERIC_RATING_PATTERN,))

            expected_type = "text" if args.reverse else "double precision"
            with conn.cursor() as cur:
                for table_name in tables:
                    cur.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table_name)))
                    if int(cur.fetchone()[0]) != before_rows[table_name]:
                        raise RuntimeError(f"row count changed for {table_name}")
                    if column_type(conn, table_name) != expected_type:
                        raise RuntimeError(f"type verification failed for {table_name}")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        print(f"mode={'reverse' if args.reverse else 'apply'} changed={len(tables)}")


if __name__ == "__main__":
    main()
