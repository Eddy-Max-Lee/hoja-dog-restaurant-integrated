#!/usr/bin/env python3
import json
import sys

sys.path.append("/code/hoja_dog_integrated/bot/src")

from myGeo import GeoManager
from myHuggin import HugginManager
from linet import _build_food_journal_url, _build_google_map_flex, _build_structured_summary, _merge_conclusion_with_google


def is_unknown(v):
    if v is None:
        return True
    return str(v).strip().lower() in {"", "unknown", "不知道", "none", "null"}


def run():
    manager = HugginManager()
    stripped = manager._strip_rating_mentions("整體表現不錯，Google 4.6星，好評不少，但尖峰時段需排隊。")
    if "Google" in stripped or "4.6" in stripped or "星" in stripped:
        print("\nRESULT=FAIL: rating mentions were not stripped from critic review.")
        return 1

    samples = [
        {"name": "麗華園水餃", "address": "高雄市鳳山區國興街2巷2號"},
        {"name": "鼎泰豐", "address": "台北市大安區信義路二段194號"},
    ]

    geo = GeoManager()
    reports = []
    for s in samples:
        meta = geo.enrich_restaurant_with_google(s["name"], s["address"])
        unknown_count = sum(
            1
            for key in ["latitude", "longitude", "gmap_link", "rating", "good_review", "bad_review"]
            if is_unknown(meta.get(key))
        )
        reports.append({"sample": s, "meta": meta, "unknown_count": unknown_count})

    demo_data = {
        "店家名稱": "測試餐廳",
        "店家地址": "台北市中正區忠孝西路一段",
        "評語": "原始IG評語",
        "推薦餐點": "牛肉麵、小菜",
        "預約方式": "電話預約",
    }
    merged = _merge_conclusion_with_google(
        demo_data,
        reports[0]["meta"] if reports else {"rating": "不知道", "good_review": "不知道", "bad_review": "不知道"},
    )
    summary = _build_structured_summary(demo_data)
    flex = _build_google_map_flex(
        reports[0]["meta"].get("gmap_link", "https://www.google.com/maps") if reports else "https://www.google.com/maps",
        "測試餐廳",
        food_journal_url="https://twtools.xyz/u/redirect?lat=25&lng=121&notebook_id=group:test",
    )

    print("=== Google Enrich Report ===")
    print(json.dumps(reports, ensure_ascii=False, indent=2))
    print("\n=== Summary Preview ===")
    print(summary)
    unknown_terms = ["不知道", "Unknown", "未知"]
    unknown_hits = sum(summary.count(t) for t in unknown_terms)
    print(f"summary_unknown_hits={unknown_hits}")
    print("\n=== Conclusion Preview ===")
    print(merged)

    rich_demo = {
        "店家名稱": "高品質測試店",
        "店家地址": "台北市大安區測試路1號",
        "評語": "IG有特色描述",
        "推薦餐點": "拉麵、炸雞",
        "預約方式": "電話 02-1234-5678",
    }
    _merge_conclusion_with_google(
        rich_demo,
        {
            "rating": "4.6",
            "good_review": "份量很足、服務親切",
            "bad_review": "尖峰時段需排隊",
        },
    )
    if "Google" in rich_demo["評語"] or "4.6" in rich_demo["評語"] or "星" in rich_demo["評語"]:
        print("\nRESULT=FAIL: merged review still mentions Google rating.")
        return 1
    if rich_demo["評語"] != "IG有特色描述":
        print("\nRESULT=FAIL: merged review should preserve original post summary.")
        return 1
    rich_summary = _build_structured_summary(rich_demo)
    rich_unknown_hits = sum(rich_summary.count(t) for t in unknown_terms)
    print("\n=== Rich Summary Preview ===")
    print(rich_summary)
    print(f"rich_summary_unknown_hits={rich_unknown_hits}")
    print("\n=== Flex Check ===")
    print(f"alt_text={flex.alt_text}")
    try:
        contents = flex.contents
        if hasattr(contents, "as_json_dict"):
            contents = contents.as_json_dict()
        uri = contents["body"]["contents"][2]["action"]["uri"]
        print(f"uri={uri}")
        journal_uri = contents["body"]["contents"][3]["action"]["uri"]
        print(f"journal_uri={journal_uri}")
    except Exception:
        print("uri=<parse_failed>")

    journal_url = _build_food_journal_url({"地圖經度": "25.001", "地圖緯度": "121.500"}, notebook_id="group:abc")
    if journal_url != "https://twtools.xyz/u/redirect?lat=25.001&lng=121.500&notebook_id=group:abc":
        print("\nRESULT=FAIL: food journal url mismatch.")
        return 1

    all_geo_unknown = all(
        is_unknown(r["meta"].get("latitude")) and is_unknown(r["meta"].get("longitude")) for r in reports
    )
    if all_geo_unknown:
        print("\nRESULT=FAIL: all samples have unknown lat/lng. Check GOOGLE_MAPS_SERVER_API_KEY or network egress.")
        return 1

    if rich_unknown_hits > 0:
        print("\nRESULT=FAIL: rich summary still contains unknown placeholders.")
        return 1

    print("\nRESULT=PASS: at least one sample has usable geodata.")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
