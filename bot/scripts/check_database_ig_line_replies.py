#!/usr/bin/env python3
import argparse
import json
import os
import re

import psycopg2
from psycopg2 import sql

from env_loader import load_env
from myPostCrawl import PostManager


def normalize_ig_url(value):
    text = str(value or "").strip()
    match = re.search(
        r"https?://(?:www\.)?instagram\.com/(reel|p|tv)/([A-Za-z0-9_-]+)",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return ""
    return f"https://www.instagram.com/{match.group(1).lower()}/{match.group(2)}/"


def classify_crawl_result(result):
    if not isinstance(result, tuple) or len(result) < 2:
        return "malformed"
    text = str(result[1] or "").strip()
    if not text or text.lower() in {"unknown", "unknown.", "none"}:
        return "fallback"
    return "content"


def _database_connection():
    load_env()
    connection = psycopg2.connect(
        dbname=os.getenv("POSTGRES_DB", "hoja"),
        user=os.getenv("POSTGRES_USER", "postgres"),
        password=os.getenv("POSTGRES_PASSWORD", "hoja"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
    )
    connection.set_session(readonly=True, autocommit=False)
    return connection


def fetch_database_ig_urls(connection, limit):
    urls = []
    seen = set()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT table_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND column_name = 'post_url'
            ORDER BY table_name
            """
        )
        tables = [row[0] for row in cursor.fetchall()]
        for table_name in tables:
            remaining = limit - len(urls)
            if remaining <= 0:
                break
            cursor.execute(
                sql.SQL(
                    "SELECT DISTINCT post_url FROM {} "
                    "WHERE post_url ILIKE %s AND BTRIM(post_url) <> '' LIMIT %s"
                ).format(sql.Identifier(table_name)),
                ("%instagram.com/%", remaining),
            )
            for (raw_url,) in cursor.fetchall():
                normalized = normalize_ig_url(raw_url)
                if not normalized or normalized in seen:
                    continue
                seen.add(normalized)
                urls.append(normalized)
                if len(urls) >= limit:
                    break
    connection.rollback()
    return urls


def run_smoke(limit):
    connection = _database_connection()
    try:
        urls = fetch_database_ig_urls(connection, limit)
    finally:
        connection.close()

    results = []
    for index, url in enumerate(urls, start=1):
        try:
            crawl_result = PostManager.getIgPost(url)
            status = classify_crawl_result(crawl_result)
            author = crawl_result[0] if isinstance(crawl_result, tuple) and crawl_result else ""
            text = crawl_result[1] if isinstance(crawl_result, tuple) and len(crawl_result) > 1 else ""
            row = {
                "case": index,
                "url": url,
                "status": status,
                "author_present": bool(str(author or "").strip() not in {"", "unknown_user"}),
                "text_length": len(str(text or "").strip()),
            }
        except Exception as err:
            row = {
                "case": index,
                "url": url,
                "status": "error",
                "error_type": type(err).__name__,
            }
        results.append(row)
        print(json.dumps(row, ensure_ascii=False))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Read-only smoke check for database Instagram URLs"
    )
    parser.add_argument("--limit", type=int, default=4)
    args = parser.parse_args(argv)
    if args.limit < 1 or args.limit > 20:
        parser.error("--limit must be between 1 and 20")

    results = run_smoke(args.limit)
    summary = {
        "requested": args.limit,
        "checked": len(results),
        "content": sum(row.get("status") == "content" for row in results),
        "fallback": sum(row.get("status") == "fallback" for row in results),
        "failed": sum(row.get("status") not in {"content", "fallback"} for row in results),
    }
    print(json.dumps({"summary": summary}, ensure_ascii=False))
    return 0 if results and summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
