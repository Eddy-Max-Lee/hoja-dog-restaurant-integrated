#!/usr/bin/env python3
"""Restore legacy notebook rows for places that only reached normalized storage.

Until 2026-10-29 the Recorder skipped its legacy mirror write unless
HOJA_PLACE_DUAL_WRITE was set, so places imported from LINE into
storage-version-1 notebooks never reached the legacy table that the web map
and detail pages read.  This rebuilds those rows from normalized storage.

The rebuilt ``location_id`` uses the Recorder's original formula
(name | address | Google Maps URL), so detail links already sent in LINE
messages resolve again.  Every inserted row carries
``detail_json.backfilled_from_place_id``, which identifies it for rollback.

Dry run by default; pass ``--apply`` to write.
"""

import argparse
import sys

from psycopg2 import sql
from psycopg2.extras import RealDictCursor

from hoja_place_core.database import connect_from_environment
from mypsdb import DatabaseManager, _build_location_id, _is_unknown_value

PLACES_SQL = """
SELECT p.place_id::text AS place_id, p.display_name, p.formatted_address,
       p.latitude, p.longitude, p.phone,
       np.private_metadata_json AS private_metadata,
       cache.payload_json AS cache
FROM hoja_notebook_places AS np
JOIN hoja_places AS p ON p.place_id = np.place_id
LEFT JOIN hoja_place_provider_cache AS cache
       ON cache.place_id = p.place_id
      AND cache.cache_kind = 'place_details'
      AND cache.provider = 'google_maps'
WHERE np.notebook_id = %s
  AND p.merged_into_place_id IS NULL
ORDER BY np.created_at
"""

SOURCES_SQL = """
SELECT s.provider, s.original_url, s.source_author, s.source_payload
FROM hoja_notebook_places AS np
JOIN hoja_notebook_place_sources AS nps ON nps.notebook_place_id = np.notebook_place_id
JOIN hoja_place_sources AS s ON s.source_id = nps.source_id
WHERE np.notebook_id = %s AND np.place_id = %s
ORDER BY s.created_at DESC
"""


def _text(value):
    return str(value or "").strip()


def _or_unknown(value):
    text = _text(value)
    return text if text else "不知道"


def _existing_rows(conn, table_name):
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT location_id, shop_name, gmap_link FROM {}").format(sql.Identifier(table_name))
        )
        rows = cur.fetchall()
    return {
        "ids": {_text(row[0]) for row in rows if _text(row[0])},
        "names": {_text(row[1]).lower() for row in rows if _text(row[1])},
        "gmaps": {_text(row[2]).lower() for row in rows if not _is_unknown_value(row[2])},
    }


def build_legacy_payload(place, sources):
    """Map one normalized place onto the Recorder payload ``insert_data_into_db`` expects."""
    cache = place.get("cache") or {}
    private = place.get("private_metadata") or {}
    google = next((s for s in sources if s["provider"] == "google_maps" and _text(s["original_url"])), None)
    post = next((s for s in sources if s["provider"] != "google_maps" and _text(s["original_url"])), None)
    gmap_link = _text(google["original_url"]) if google else ""
    post_payload = (post or {}).get("source_payload") or {}
    dishes = next(
        (_text((s.get("source_payload") or {}).get("recommended_dishes")) for s in sources
         if _text((s.get("source_payload") or {}).get("recommended_dishes"))),
        "",
    )
    user_review = _text(private.get("user_review"))
    detail_json = dict(cache.get("detail_json") or {})
    for key in ("google_gemini_summary", "google_gemini_summary_source", "google_gemini_disclosure"):
        if cache.get(key):
            detail_json[key] = cache[key]
    detail_json["backfilled_from_place_id"] = place["place_id"]

    name = _text(place["display_name"])
    address = _text(place["formatted_address"])
    return {
        "location_id": _build_location_id(name, address, gmap_link),
        "店家名稱": name,
        "店家地址": address,
        "評語": _or_unknown(user_review),
        "你的評價": _or_unknown(user_review),
        "推薦餐點": _or_unknown(dishes),
        "預約方式": _or_unknown(cache.get("reservation_info") or place.get("phone")),
        "地圖經度": _text(place["latitude"]) or "Unknown",
        "地圖緯度": _text(place["longitude"]) or "Unknown",
        "貼文連結": _text(post["original_url"]) if post else (gmap_link or "Unknown"),
        "貼文作者": _text(post_payload.get("source_author") or (post or {}).get("source_author")),
        "gmap_link": gmap_link or "Unknown",
        "Google星等": cache.get("google_rating"),
        "Google評價": _or_unknown(cache.get("google_review")),
        "google_good_review": _or_unknown(cache.get("google_good_review")),
        "google_bad_review": _or_unknown(cache.get("google_bad_review")),
        "booking_url": _text(cache.get("booking_url")),
        "google_rating_count": cache.get("google_rating_count"),
        "營業時間": _or_unknown(cache.get("opening_hours_text")),
        "opening_hours_raw": cache.get("opening_hours_raw"),
        "opening_hours_structured": cache.get("opening_hours_structured"),
        "source_trace": post_payload.get("source_trace") or {},
        "detail_json": detail_json,
    }


def _already_mirrored(payload, place_id, existing):
    web_import_id = _build_location_id("", "", f"normalized-place:{place_id}")
    if payload["location_id"] in existing["ids"] or web_import_id in existing["ids"]:
        return "same location_id"
    if payload["gmap_link"].lower() in existing["gmaps"]:
        return "same Google Maps link"
    if payload["店家名稱"].lower() in existing["names"]:
        return "same name"
    return ""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="insert the missing rows (default: dry run)")
    parser.add_argument("--notebook", help="only this notebook_id")
    args = parser.parse_args(argv)

    conn = connect_from_environment()
    inserted = skipped = 0
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT notebook_id, source_table_name FROM hoja_notebooks "
                "WHERE COALESCE(storage_version, 1) = 1 AND COALESCE(source_table_name, '') <> ''"
                + (" AND notebook_id = %s" if args.notebook else "")
                + " ORDER BY notebook_id",
                (args.notebook,) if args.notebook else None,
            )
            notebooks = cur.fetchall()

        for notebook_id, table_name in notebooks:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(PLACES_SQL, (notebook_id,))
                places = cur.fetchall()
            if not places:
                continue

            manager = DatabaseManager(table_name)
            try:
                manager.check_and_create_table()
                existing = _existing_rows(manager.conn, table_name)
                for place in places:
                    with conn.cursor(cursor_factory=RealDictCursor) as cur:
                        cur.execute(SOURCES_SQL, (notebook_id, place["place_id"]))
                        sources = cur.fetchall()
                    payload = build_legacy_payload(place, sources)
                    reason = _already_mirrored(payload, place["place_id"], existing)
                    if reason:
                        skipped += 1
                        print(f"skip   {table_name}  {payload['店家名稱']}  ({reason})")
                        continue
                    print(f"{'insert' if args.apply else 'would '} {table_name}  {payload['店家名稱']}  location_id={payload['location_id']}")
                    if args.apply:
                        manager.insert_data_into_db(payload)
                    existing["ids"].add(payload["location_id"])
                    existing["names"].add(payload["店家名稱"].lower())
                    inserted += 1
            finally:
                manager.close()
    finally:
        conn.close()

    verb = "inserted" if args.apply else "would insert"
    print(f"{verb} {inserted}, skipped {skipped}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
