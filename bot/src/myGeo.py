import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.parse
from difflib import SequenceMatcher
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.wait import WebDriverWait
from selenium.webdriver.common.by import By
from selenium import webdriver
import time
import googlemaps
import requests

from mypsdb import DatabaseManager
from myHuggin import HugginManager
from google_matcher import rank_candidates, route_ranked_candidates
from env_loader import load_env
from hoja_place_core.google_places import GooglePlacesClient

class GeoManager:
    def __init__(self):
        load_env()
        self.tos_url = 'https://map.tgos.tw/TGOSCloudMap?addr='
        self.map_zoom_level = 12
        key_candidates = [
            ("GOOGLE_MAPS_SERVER_API_KEY", os.getenv("GOOGLE_MAPS_SERVER_API_KEY")),
            ("GOOGLE_PLACES_API_KEY", os.getenv("GOOGLE_PLACES_API_KEY")),
            ("GOOGLE_MAPS_API_KEY", os.getenv("GOOGLE_MAPS_API_KEY")),
            ("GOOGLE_API_KEY", os.getenv("GOOGLE_API_KEY")),
        ]
        self.google_maps_api_key = None
        self.google_maps_api_key_source = None
        for key_name, key_value in key_candidates:
            if key_value:
                self.google_maps_api_key = key_value
                self.google_maps_api_key_source = key_name
                break
        self._gmaps_client = None
        if self.google_maps_api_key:
            try:
                self._gmaps_client = googlemaps.Client(key=self.google_maps_api_key)
                print(f"GeoManager using google key source: {self.google_maps_api_key_source}")
            except Exception as err:
                print(f"Init googlemaps client failed: {err}")

        self._google_places_client = GooglePlacesClient(
            api_key=self.google_maps_api_key,
            transport=requests,
        )

        self.amap_api_key = (os.getenv("AMAP_API_KEY") or os.getenv("GAODE_API_KEY") or "").strip()

    def _is_unknown(self, value):
        if value is None:
            return True
        text = str(value).strip().lower()
        return text in {"", "unknown", "未知", "不知道", "none", "null"}

    def _build_gmap_link(self, lat, lng, place_id=None):
        if place_id:
            return f"https://www.google.com/maps/search/?api=1&query={lat},{lng}&query_place_id={place_id}"
        return f"https://www.google.com/maps/search/?api=1&query={lat},{lng}"

    def _build_gmap_place_link(self, place_id):
        return f"https://www.google.com/maps/place/?q=place_id:{place_id}"

    def _build_gmap_link_by_query(self, query):
        encoded = urllib.parse.quote_plus(str(query))
        return f"https://www.google.com/maps/search/?api=1&query={encoded}"

    def _super_bad_enabled(self):
        enabled = str(os.getenv("HOJA_SUPER_BAD_ENABLED", "0")).strip().lower() in {"1", "true", "yes", "on"}
        scraper_dir = str(os.getenv("HOJA_GOOGLE_REVIEWS_SCRAPER_DIR", "")).strip()
        return bool(enabled and scraper_dir)

    def _run_super_bad_pipeline(self, target):
        target_text = str(target or "").strip()
        if not target_text or not self._super_bad_enabled():
            return None

        root_dir = Path(__file__).resolve().parent.parent
        pipeline_path = root_dir / "scripts" / "run_google_low_reviews_pipeline.py"
        scraper_dir = str(os.getenv("HOJA_GOOGLE_REVIEWS_SCRAPER_DIR", "")).strip()
        if not pipeline_path.exists():
            print(f"super bad pipeline script missing: {pipeline_path}")
            return None
        if not scraper_dir or not Path(scraper_dir).exists():
            print(
                "super bad review scraper directory missing. "
                "Set HOJA_GOOGLE_REVIEWS_SCRAPER_DIR to google-reviews-scraper-pro path."
            )
            return None

        configured_run_root = os.getenv("HOJA_SUPER_BAD_RUNS_DIR")
        if configured_run_root:
            run_root = Path(configured_run_root)
        else:
            run_root = Path(tempfile.gettempdir()) / f"hoja_super_bad_runs_{os.getuid()}"
        run_key = hashlib.sha256(target_text.encode("utf-8")).hexdigest()[:16]
        output_dir = run_root / run_key
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as err:
            print(f"super bad pipeline output directory unavailable: {err}")
            return None
        review_sort = str(os.getenv("HOJA_SUPER_BAD_SORT", "newest")).strip().lower()
        if review_sort not in {"newest", "highest", "lowest", "relevance"}:
            review_sort = "newest"

        cmd = [
            "python3",
            str(pipeline_path),
            "--target",
            target_text,
            "--scraper-dir",
            scraper_dir,
            "--max-reviews",
            str(int(os.getenv("HOJA_SUPER_BAD_MAX_REVIEWS", "100"))),
            "--sort",
            review_sort,
            "--output-dir",
            str(output_dir),
            "--bad-super-py",
            str(root_dir / "bad_super.py"),
            "--batch-size",
            str(int(os.getenv("HOJA_SUPER_BAD_BATCH_SIZE", "25"))),
            "--max-text-chars",
            str(int(os.getenv("HOJA_SUPER_BAD_MAX_TEXT_CHARS", "600"))),
        ]
        codex_model = str(os.getenv("HOJA_SUPER_BAD_CODEX_MODEL", "")).strip()
        if codex_model:
            cmd.extend(["--codex-model", codex_model])
        result = subprocess.run(cmd, cwd=str(root_dir), text=True, capture_output=True, check=False, env=dict(os.environ))
        if result.returncode != 0:
            print(
                "super bad pipeline failed:\n"
                f"stdout(last2000)=\n{(result.stdout or '')[-2000:]}\n"
                f"stderr(last2000)=\n{(result.stderr or '')[-2000:]}"
            )
            return None

        results_path = output_dir / "bad_super" / "results.json"
        if not results_path.exists():
            print(f"super bad results not found: {results_path}")
            return None
        try:
            return json.loads(results_path.read_text(encoding="utf-8"))
        except Exception as err:
            print(f"load super bad results failed: {err}")
            return None

    def _attach_super_bad_review(self, result, target):
        payload = self._run_super_bad_pipeline(target)
        if not isinstance(payload, dict):
            return result

        summary = payload.get("summary", {})
        if isinstance(summary, dict):
            result["review_suspicion_score"] = int(summary.get("review_suspicion_score", 0) or 0)
            result["review_suspicion_level"] = str(summary.get("review_suspicion_level", "") or "").strip()
            reasons = summary.get("review_suspicion_reasons", [])
            result["review_suspicion_reasons"] = reasons if isinstance(reasons, list) else []

        rows = payload.get("rows", [])
        super_bad_rows = [row for row in rows if isinstance(row, dict) and row.get("super_bad")]
        result["super_bad_count"] = len(super_bad_rows)
        if not super_bad_rows:
            return result

        top = sorted(
            super_bad_rows,
            key=lambda row: (int(row.get("score", 0)), len(str(row.get("text") or ""))),
            reverse=True,
        )[0]
        result["super_bad_review"] = str(top.get("text") or "").strip()
        result["super_bad_reason"] = str(top.get("reason") or "").strip()
        result["super_bad_category"] = str(top.get("category") or "other").strip()
        result["super_bad_score"] = int(top.get("score", 0) or 0)
        result["bad_review"] = result["super_bad_review"] or result.get("bad_review", "不知道")
        return result

    def _build_amap_link(self, lat, lng, shop_name=""):
        name = urllib.parse.quote(str(shop_name or "店家"))
        return f"https://uri.amap.com/marker?position={lng},{lat}&name={name}"

    def _looks_like_china(self, text):
        t = str(text or "")
        if not t:
            return False
        keywords = [
            "中国", "中國", "大陆", "大陸", "北京", "上海", "深圳", "广州", "廣州", "杭州", "成都",
            "重庆", "重慶", "天津", "南京", "武汉", "武漢", "西安", "苏州", "蘇州", "厦门", "廈門",
            "province", "china",
        ]
        return any(k.lower() in t.lower() for k in keywords)

    def _amap_text_search(self, keyword, city=""):
        if not self.amap_api_key or not keyword:
            return None
        try:
            resp = requests.get(
                "https://restapi.amap.com/v5/place/text",
                params={
                    "key": self.amap_api_key,
                    "keywords": str(keyword),
                    "region": str(city or ""),
                    "show_fields": "business,indoor,navi,photos",
                    "page_size": 5,
                },
                timeout=8,
            )
            data = resp.json() if resp.ok else {}
            pois = data.get("pois", []) if isinstance(data, dict) else []
            if not pois:
                return None
            return pois[0]
        except Exception as err:
            print(f"amap text search failed: {err}")
            return None

    def _compose_store_query(self, shop_name, address):
        parts = []
        if not self._is_unknown(shop_name):
            parts.append(str(shop_name).strip())
        if not self._is_unknown(address):
            parts.append(str(address).strip())
        return " ".join(parts).strip()

    def _resolve_google_map_final_url(self, map_link):
        link = str(map_link or "").strip()
        if not link:
            return ""
        try:
            resp = requests.get(
                link,
                headers={"User-Agent": "hoja-ai-restaurant-recorder/1.0"},
                allow_redirects=True,
                timeout=8,
            )
            final_url = str(resp.url or "").strip()
            return final_url or link
        except Exception as err:
            print(f"resolve google map final url failed: {err}")
            return link

    def _extract_place_id_from_map_url(self, map_url):
        parsed = urllib.parse.urlparse(str(map_url or ""))
        qs = urllib.parse.parse_qs(parsed.query)

        for key in ("query_place_id", "place_id"):
            values = qs.get(key, [])
            if values and str(values[0]).strip():
                return str(values[0]).strip()

        for key in ("q", "query"):
            values = qs.get(key, [])
            if not values:
                continue
            text = str(values[0]).strip()
            m = re.search(r"place_id:([A-Za-z0-9_-]+)", text)
            if m:
                return m.group(1)
        return ""

    def _extract_coords_from_map_url(self, map_url):
        url_text = str(map_url or "")
        parsed = urllib.parse.urlparse(url_text)
        qs = urllib.parse.parse_qs(parsed.query)

        def _from_text(text):
            m = re.search(r"(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)", str(text or ""))
            if not m:
                return None, None
            return m.group(1), m.group(2)

        for key in ("q", "query", "center", "ll"):
            values = qs.get(key, [])
            if not values:
                continue
            lat, lng = _from_text(values[0])
            if lat and lng:
                return lat, lng

        m_path = re.search(r"@(-?\d+\.\d+),(-?\d+\.\d+)", parsed.path or "")
        if m_path:
            return m_path.group(1), m_path.group(2)
        return None, None

    def _extract_query_from_map_url(self, map_url):
        parsed = urllib.parse.urlparse(str(map_url or ""))
        qs = urllib.parse.parse_qs(parsed.query)

        for key in ("q", "query"):
            values = qs.get(key, [])
            if not values:
                continue
            text = urllib.parse.unquote_plus(str(values[0]).strip())
            if not text:
                continue
            if re.search(r"^-?\d+\.\d+\s*,\s*-?\d+\.\d+$", text):
                continue
            if text.startswith("place_id:"):
                continue
            return text

        path = urllib.parse.unquote_plus(parsed.path or "")
        m = re.search(r"/maps/(place|search)/([^/@?]+)", path, flags=re.IGNORECASE)
        if m:
            text = str(m.group(2)).replace("+", " ").strip()
            if text:
                return text
        return ""

    def _result_from_places_detail(self, detail):
        result = {
            "shop_name": "Unknown",
            "google_address": "Unknown",
            "latitude": "Unknown",
            "longitude": "Unknown",
            "gmap_link": "Unknown",
            "rating": "不知道",
            "good_review": "不知道",
            "bad_review": "不知道",
            "reservation_info": "不知道",
            "google_gemini_summary": "",
            "google_gemini_summary_source": "",
            "google_gemini_disclosure": "",
            "place_id": "",
            "primary_type": "",
            "types": [],
        }
        if not isinstance(detail, dict):
            return result

        display_name = (detail.get("displayName") or {}).get("text")
        result["place_id"] = str(detail.get("id") or "").strip()
        result["primary_type"] = str(detail.get("primaryType") or "").strip()
        result["types"] = list(detail.get("types") or [])
        if display_name:
            result["shop_name"] = str(display_name).strip()
        if detail.get("formattedAddress"):
            result["google_address"] = str(detail.get("formattedAddress")).strip()
        loc = detail.get("location") or {}
        if loc.get("latitude") is not None and loc.get("longitude") is not None:
            result["latitude"] = str(loc.get("latitude"))
            result["longitude"] = str(loc.get("longitude"))
        if detail.get("googleMapsUri"):
            result["gmap_link"] = str(detail.get("googleMapsUri")).strip()
        if detail.get("rating") is not None:
            result["rating"] = str(detail.get("rating"))
        good, bad = self._extract_good_bad_review(detail.get("reviews", []))
        result["good_review"] = good
        result["bad_review"] = bad
        gemini_summary, gemini_summary_source, gemini_disclosure = self._extract_google_gemini_summary(detail)
        result["google_gemini_summary"] = gemini_summary
        result["google_gemini_summary_source"] = gemini_summary_source
        result["google_gemini_disclosure"] = gemini_disclosure
        result["reservation_info"] = self._extract_reservation_info_from_new_detail(detail)
        return result

    def get_restaurant_from_google_map_link(self, map_link, strategy="robust", attach_super_bad=True, parse_only=False):
        result = {
            "shop_name": "Unknown",
            "google_address": "Unknown",
            "latitude": "Unknown",
            "longitude": "Unknown",
            "gmap_link": str(map_link or "").strip() or "Unknown",
            "rating": "不知道",
            "good_review": "不知道",
            "bad_review": "不知道",
            "reservation_info": "不知道",
        }
        if not self._gmaps_client:
            print("GOOGLE_MAPS_API_KEY missing/invalid, skip google map link resolve.")
            if attach_super_bad and not parse_only:
                self._attach_super_bad_review(result, map_link)
            return result

        final_url = self._resolve_google_map_final_url(map_link)
        if final_url:
            result["gmap_link"] = final_url

        place_id = self._extract_place_id_from_map_url(final_url)
        query_text = self._extract_query_from_map_url(final_url)
        lat, lng = self._extract_coords_from_map_url(final_url)
        if lat and lng:
            result["latitude"] = str(lat)
            result["longitude"] = str(lng)

        if place_id:
            try:
                detail = self._places_new_details(place_id)
                detail_result = self._result_from_places_detail(detail)
                result.update(detail_result)
            except Exception as err:
                print(f"get_restaurant_from_google_map_link place details failed: {err}")

        if self._is_unknown(result["shop_name"]) and query_text:
            try:
                candidates = [
                    self._candidate_from_places_new(p)
                    for p in self._places_new_text_search(query_text, max_count=5)
                ]
                if candidates:
                    target_lat = float(lat) if lat else None
                    target_lng = float(lng) if lng else None
                    best = self._pick_best_candidate(
                        candidates=candidates,
                        shop_name=query_text,
                        address="",
                        target_lat=target_lat,
                        target_lng=target_lng,
                    ) or candidates[0]
                    place_id = best.get("place_id") or place_id
                    if best.get("name"):
                        result["shop_name"] = str(best.get("name")).strip()
                    if best.get("formatted_address"):
                        result["google_address"] = str(best.get("formatted_address")).strip()
                    loc = best.get("geometry", {}).get("location", {})
                    if loc.get("lat") is not None and loc.get("lng") is not None:
                        result["latitude"] = str(loc.get("lat"))
                        result["longitude"] = str(loc.get("lng"))
                    if best.get("rating") is not None:
                        result["rating"] = str(best.get("rating"))
                    result["place_id"] = str(place_id or "").strip()
                    result["primary_type"] = str(best.get("primary_type") or "").strip()
                    result["types"] = list(best.get("types") or [])
                    if best.get("googleMapsUri"):
                        result["gmap_link"] = str(best.get("googleMapsUri")).strip()
                    elif place_id:
                        result["gmap_link"] = self._build_gmap_place_link(place_id)
            except Exception as err:
                print(f"get_restaurant_from_google_map_link text search failed: {err}")

        if parse_only:
            # Use URL/Places data only: no matching arbitration, rewrite or review scan.
            if self._is_unknown(result["shop_name"]) and query_text:
                result["shop_name"] = query_text
            return result

        seed_shop = result["shop_name"] if not self._is_unknown(result["shop_name"]) else query_text
        if not self._is_unknown(seed_shop) or not self._is_unknown(result["google_address"]):
            enriched = self.enrich_restaurant_with_google(
                shop_name=seed_shop if not self._is_unknown(seed_shop) else "",
                address=result["google_address"] if not self._is_unknown(result["google_address"]) else "",
                strategy=strategy,
                attach_super_bad=attach_super_bad,
            )
            if not self._is_unknown(enriched.get("latitude")):
                result["latitude"] = enriched.get("latitude")
            if not self._is_unknown(enriched.get("longitude")):
                result["longitude"] = enriched.get("longitude")
            if not self._is_unknown(enriched.get("gmap_link")):
                result["gmap_link"] = enriched.get("gmap_link")
            if not self._is_unknown(enriched.get("google_address")):
                result["google_address"] = enriched.get("google_address")
            if not self._is_unknown(enriched.get("rating")):
                result["rating"] = enriched.get("rating")
            if not self._is_unknown(enriched.get("good_review")):
                result["good_review"] = enriched.get("good_review")
            if not self._is_unknown(enriched.get("bad_review")):
                result["bad_review"] = enriched.get("bad_review")
            if not self._is_unknown(enriched.get("reservation_info")):
                result["reservation_info"] = enriched.get("reservation_info")
            if enriched.get("google_gemini_summary"):
                result["google_gemini_summary"] = enriched.get("google_gemini_summary")
                result["google_gemini_summary_source"] = enriched.get("google_gemini_summary_source", "")
                result["google_gemini_disclosure"] = enriched.get("google_gemini_disclosure", "")
            if enriched.get("_selected_place_id"):
                result["place_id"] = str(enriched.get("_selected_place_id")).strip()
            if enriched.get("primary_type"):
                result["primary_type"] = str(enriched.get("primary_type")).strip()
            if enriched.get("types"):
                result["types"] = list(enriched.get("types") or [])

        if self._is_unknown(result["shop_name"]) and query_text:
            result["shop_name"] = query_text
        if self._is_unknown(result["gmap_link"]) and final_url:
            result["gmap_link"] = final_url
        review_target = result.get("gmap_link") if not self._is_unknown(result.get("gmap_link")) else (query_text or map_link)
        if attach_super_bad and not parse_only:
            self._attach_super_bad_review(result, review_target)
        return result

    def _fallback_geocode_nominatim(self, address):
        if self._is_unknown(address):
            return None
        try:
            resp = requests.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": address, "format": "json", "limit": 1, "accept-language": "zh-TW"},
                headers={"User-Agent": "hoja-ai-restaurant-recorder/1.0"},
                timeout=8,
            )
            if not resp.ok:
                return None
            payload = resp.json()
            if not payload:
                return None
            top = payload[0]
            lat = top.get("lat")
            lon = top.get("lon")
            if lat and lon:
                return str(lat), str(lon)
        except Exception as err:
            print(f"Nominatim fallback error: {err}")
        return None

    def _extract_good_bad_review(self, reviews):
        if not reviews:
            return "不知道", "不知道"

        def _review_text(item):
            txt = item.get("text")
            if isinstance(txt, dict):
                return txt.get("text", "")
            return txt or ""

        valid_reviews = [r for r in reviews if isinstance(r, dict)]
        if not valid_reviews:
            return "不知道", "不知道"

        def _is_actionable_review(text):
            normalized = re.sub(r"\s+", " ", str(text or "")).strip()
            if len(normalized) < 10:
                return False
            if len(normalized) > 160:
                normalized = normalized[:160]

            weak_patterns = [
                r"^(好吃|難吃|普通|讚|棒|推|還好|不錯|可以|雷)$",
                r"^(個人|我覺得|我自己|看人|見仁見智)",
                r"(店員|老闆).*(帥|美|可愛)",
                r"(心情|情緒|感覺)",
                r"(幹|垃圾|爛死|傻眼|無語)",
            ]
            if any(re.search(pattern, normalized, flags=re.IGNORECASE) for pattern in weak_patterns):
                return False

            common_topics = [
                "餐", "飯", "麵", "湯", "肉", "魚", "菜", "甜點", "咖啡", "飲料",
                "口味", "味道", "份量", "價格", "價位", "排隊", "候位", "上菜", "服務",
                "環境", "座位", "空間", "衛生", "清潔", "油煙", "停車", "菜單", "訂位",
            ]
            return any(topic in normalized for topic in common_topics)

        sorted_desc = sorted(valid_reviews, key=lambda r: r.get("rating", 0), reverse=True)
        sorted_asc = sorted(valid_reviews, key=lambda r: r.get("rating", 5))

        good_candidates = [
            r for r in sorted_desc
            if r.get("rating", 0) >= 4 and _is_actionable_review(_review_text(r))
        ][:5]

        bad_candidates = [
            r for r in sorted_asc
            if r.get("rating", 5) <= 1 and _is_actionable_review(_review_text(r))
        ][:5]
        if not bad_candidates:
            bad_candidates = [
                r for r in sorted_asc
                if r.get("rating", 5) <= 2 and _is_actionable_review(_review_text(r))
            ][:5]

        def _merge_text(candidates, limit=5):
            texts = []
            for r in candidates[:limit]:
                t = str(_review_text(r)).strip()
                if t and t not in texts:
                    texts.append(t)
            return "；".join(texts) if texts else "不知道"

        good_text = _merge_text(good_candidates)
        bad_text = _merge_text(bad_candidates)
        return good_text, bad_text

    def _normalize_phone_compact(self, phone):
        text = str(phone or "").strip()
        if not text:
            return ""
        return re.sub(r"\s+", "", text)

    def _extract_reservation_info_from_new_detail(self, detail):
        if not isinstance(detail, dict):
            return "不知道"
        phone = self._normalize_phone_compact(
            detail.get("nationalPhoneNumber")
            or detail.get("internationalPhoneNumber")
            or ""
        )
        website = str(detail.get("websiteUri") or "").strip()
        parts = []
        if phone:
            parts.append(f"電話: {phone}")
        if website:
            parts.append(f"官網: {website}")
        return "；".join(parts) if parts else "不知道"

    def _places_new_text_search(self, query, max_count=8, location_bias=None):
        url = "https://places.googleapis.com/v1/places:searchText"
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": self.google_maps_api_key,
            "X-Goog-FieldMask": ",".join(
                [
                    "places.id",
                    "places.displayName",
                    "places.formattedAddress",
                    "places.location",
                    "places.rating",
                    "places.userRatingCount",
                    "places.types",
                    "places.primaryType",
                    "places.googleMapsUri",
                ]
            ),
        }
        payload = {
            "textQuery": query,
            "languageCode": "zh-TW",
            "regionCode": "TW",
            "maxResultCount": max_count,
        }
        if isinstance(location_bias, dict):
            payload["locationBias"] = location_bias
        resp = requests.post(url, headers=headers, json=payload, timeout=10)
        if not resp.ok:
            raise RuntimeError(f"Places API (New) text search failed: {resp.status_code} {resp.text[:300]}")
        data = resp.json()
        return data.get("places", []) if isinstance(data, dict) else []

    def _places_new_details(self, place_id):
        client = getattr(self, "_google_places_client", None)
        if client is None:
            client = GooglePlacesClient(api_key=self.google_maps_api_key, transport=requests)
            self._google_places_client = client
        return client.get_details(place_id)

    @staticmethod
    def _extract_google_gemini_summary(detail):
        if not isinstance(detail, dict):
            return "", "", ""

        review_summary = detail.get("reviewSummary") or {}
        review_text = ((review_summary.get("text") or {}).get("text") or "").strip()
        review_disclosure = ((review_summary.get("disclosureText") or {}).get("text") or "").strip()
        if review_text:
            return review_text, "review", review_disclosure

        generative_summary = detail.get("generativeSummary") or {}
        overview_text = ((generative_summary.get("overview") or {}).get("text") or "").strip()
        overview_disclosure = ((generative_summary.get("disclosureText") or {}).get("text") or "").strip()
        if overview_text:
            return overview_text, "place", overview_disclosure
        return "", "", ""

    def _candidate_from_places_new(self, p):
        display_name = (p.get("displayName") or {}).get("text", "")
        loc = p.get("location", {})
        return {
            "name": display_name,
            "formatted_address": p.get("formattedAddress", ""),
            "place_id": p.get("id"),
            "geometry": {"location": {"lat": loc.get("latitude"), "lng": loc.get("longitude")}},
            "rating": p.get("rating"),
            "rating_count": p.get("userRatingCount"),
            "types": list(p.get("types") or []),
            "primary_type": str(p.get("primaryType") or ""),
            "googleMapsUri": p.get("googleMapsUri"),
        }

    def _normalize_places_time_value(self, payload):
        if not isinstance(payload, dict):
            return None
        try:
            hour = int(payload.get("hour", 0) or 0)
            minute = int(payload.get("minute", 0) or 0)
        except Exception:
            return None
        day = payload.get("day")
        try:
            day = int(day) if day is not None else None
        except Exception:
            day = None
        return {
            "day": day,
            "time": f"{hour:02d}:{minute:02d}",
            "hour": hour,
            "minute": minute,
        }

    def _normalize_opening_hours_detail(self, detail):
        if not isinstance(detail, dict):
            return None, None, None

        regular_hours = detail.get("regularOpeningHours") or {}
        current_hours = detail.get("currentOpeningHours") or {}
        raw_hours = {
            "regularOpeningHours": regular_hours if isinstance(regular_hours, dict) else {},
            "currentOpeningHours": current_hours if isinstance(current_hours, dict) else {},
            "utcOffsetMinutes": detail.get("utcOffsetMinutes"),
        }

        source_periods = []
        if isinstance(current_hours, dict) and current_hours.get("periods"):
            source_periods = current_hours.get("periods") or []
        elif isinstance(regular_hours, dict):
            source_periods = regular_hours.get("periods") or []

        periods = []
        for period in source_periods:
            if not isinstance(period, dict):
                continue
            open_info = self._normalize_places_time_value(period.get("open"))
            close_info = self._normalize_places_time_value(period.get("close"))
            if not open_info and not close_info:
                continue
            periods.append({
                "open": open_info,
                "close": close_info,
            })

        weekday_descriptions = []
        for line in (regular_hours.get("weekdayDescriptions") or current_hours.get("weekdayDescriptions") or []):
            text = str(line or "").strip()
            if text:
                weekday_descriptions.append(text)

        open_now = current_hours.get("openNow") if isinstance(current_hours, dict) else None
        text_parts = list(weekday_descriptions)
        if open_now is True:
            text_parts.insert(0, "目前營業中")
        elif open_now is False:
            text_parts.insert(0, "目前未營業")

        opening_hours_text = "；".join(text_parts[:8]) if text_parts else "不知道"
        opening_hours_structured = {
            "source": "google_places_v1",
            "open_now": open_now if isinstance(open_now, bool) else None,
            "utc_offset_minutes": detail.get("utcOffsetMinutes"),
            "weekday_descriptions": weekday_descriptions,
            "periods": periods,
        }
        return raw_hours, opening_hours_structured, opening_hours_text

    def _normalize_text(self, text):
        if text is None:
            return ""
        s = str(text)
        # 去除常見噪音詞，避免「桐花村今日」這種名稱吃到不合理加分
        s = re.sub(r"(今日|今天|本日|當日|試營運|新開幕)$", "", s)
        s = re.sub(r"\s+", "", s)
        s = re.sub(r"[^\w\u4e00-\u9fff]", "", s)
        return s.lower()

    def _extract_house_number(self, address):
        txt = str(address or "")
        if not txt:
            return ""
        m = re.search(r"(\d{1,4}(?:之\d+)?號)", txt)
        return m.group(1) if m else ""

    def _address_number_score(self, query_addr, cand_addr):
        qn = self._extract_house_number(query_addr)
        cn = self._extract_house_number(cand_addr)
        if not qn:
            return 0.5
        if not cn:
            return 0.0
        return 1.0 if qn == cn else 0.0

    def _string_similarity(self, left, right):
        l = self._normalize_text(left)
        r = self._normalize_text(right)
        if not l or not r:
            return 0.0
        return SequenceMatcher(None, l, r).ratio()

    def _distance_score(self, target_lat, target_lng, cand_lat, cand_lng):
        if target_lat is None or target_lng is None or cand_lat is None or cand_lng is None:
            return 0.0
        d = ((target_lat - cand_lat) ** 2 + (target_lng - cand_lng) ** 2) ** 0.5
        return 1.0 / (1.0 + d * 200.0)

    def _candidate_acceptance(self, query_shop, query_addr, name_sim, addr_sim, addr_num_score):
        has_shop = bool(query_shop and not self._is_unknown(query_shop))
        has_addr = bool(query_addr and not self._is_unknown(query_addr))

        if has_addr:
            # 有門牌時，若門牌完全不符且地址相似度不高，直接拒絕
            if addr_num_score == 0.0 and addr_sim < 0.80:
                return False
            # 地址與名稱都偏低時拒絕
            if addr_sim < 0.55 and name_sim < 0.65:
                return False

        if has_shop:
            # 店名太不像，避免被關鍵字誤導（例如 Daily 被錯配）
            if name_sim < 0.45 and addr_sim < 0.75:
                return False

        return True

    def _pick_best_candidate(self, candidates, shop_name, address, target_lat, target_lng):
        if not candidates:
            return None
        best = None
        best_score = -1.0
        for cand in candidates:
            cand_name = cand.get("name", "")
            cand_addr = cand.get("formatted_address", "")
            loc = cand.get("geometry", {}).get("location", {})
            c_lat = loc.get("lat")
            c_lng = loc.get("lng")
            name_sim = self._string_similarity(shop_name, cand_name)
            addr_sim = self._string_similarity(address, cand_addr)
            addr_num_score = self._address_number_score(address, cand_addr)
            dist_sim = self._distance_score(target_lat, target_lng, c_lat, c_lng)
            if address and not self._is_unknown(address):
                addr_combined = 0.55 * addr_sim + 0.45 * addr_num_score
                score = 0.48 * name_sim + 0.37 * addr_combined + 0.15 * dist_sim
                if addr_num_score == 0.0:
                    score -= 0.20
            else:
                score = 0.78 * name_sim + 0.22 * dist_sim
            if score > best_score:
                best_score = score
                best = cand
        return best

    def _fallback_with_amap(self, result, shop_name, address):
        if not self.amap_api_key:
            return result

        query_shop = str(shop_name or "").strip()
        query_addr = str(address or "").strip()
        if not query_shop and not query_addr:
            return result

        city_hint = ""
        if self._looks_like_china(query_addr):
            city_hint = query_addr[:6]
        keyword = query_shop or query_addr
        if query_shop and query_addr:
            keyword = f"{query_shop} {query_addr}"

        poi = self._amap_text_search(keyword=keyword, city=city_hint)
        if not poi and query_shop:
            poi = self._amap_text_search(keyword=query_shop, city=city_hint)
        if not poi:
            return result

        amap_name = str(poi.get("name") or "").strip()
        amap_addr = str(poi.get("address") or "").strip()
        amap_loc = str(poi.get("location") or "").strip()
        amap_tel = str(poi.get("tel") or "").strip()
        amap_rating = str(poi.get("rating") or "").strip()

        if amap_name:
            result["shop_name"] = amap_name
        if amap_addr:
            result["google_address"] = amap_addr
        if amap_rating and not self._is_unknown(amap_rating):
            result["rating"] = amap_rating

        if amap_loc and "," in amap_loc:
            lng, lat = amap_loc.split(",", 1)
            lat = lat.strip()
            lng = lng.strip()
            if lat and lng:
                result["latitude"] = lat
                result["longitude"] = lng
                result["gmap_link"] = self._build_amap_link(lat=lat, lng=lng, shop_name=amap_name or query_shop)

        if amap_tel:
            result["reservation_info"] = f"電話: {amap_tel}"

        print(
            "amap fallback hit: "
            f"name={result.get('shop_name')} addr={result.get('google_address')} "
            f"lat={result.get('latitude')} lng={result.get('longitude')} link={result.get('gmap_link')}"
        )
        return result

    def enrich_restaurant_with_google(self, shop_name, address, strategy="robust", attach_super_bad=True, match_context=None):
        """
        Return unified google metadata for restaurant:
        lat/lng, gmap_link, rating, good_review, bad_review.
        """
        result = {
            "shop_name": shop_name if not self._is_unknown(shop_name) else "Unknown",
            "latitude": "Unknown",
            "longitude": "Unknown",
            "gmap_link": "Unknown",
            "google_address": address if not self._is_unknown(address) else "Unknown",
            "rating": "不知道",
            "good_review": "不知道",
            "bad_review": "不知道",
            "reservation_info": "不知道",
            "opening_hours_text": "不知道",
            "opening_hours_raw": None,
            "opening_hours_structured": None,
            "super_bad_review": "不知道",
            "super_bad_reason": "",
            "super_bad_category": "none",
            "super_bad_score": 0,
            "super_bad_count": 0,
            "google_gemini_summary": "",
            "google_gemini_summary_source": "",
            "google_gemini_disclosure": "",
        }
        if not self._gmaps_client:
            print("GOOGLE_MAPS_API_KEY missing/invalid, skip google enrichment.")
            fallback = self._fallback_with_amap(result, shop_name, address)
            if attach_super_bad:
                self._attach_super_bad_review(fallback, self._compose_store_query(shop_name, address))
            return fallback

        print(
            "enrich_restaurant_with_google start: "
            f"shop_name={shop_name}, address={address}, key_source={self.google_maps_api_key_source}, strategy={strategy}"
        )
        query_shop = str(shop_name).strip() if not self._is_unknown(shop_name) else ""
        query_addr = str(address).strip() if not self._is_unknown(address) else ""
        query = query_shop or query_addr
        if not query:
            print("enrich_restaurant_with_google skip: empty query")
            return result

        chosen_strategy = str(strategy or "robust").strip().lower()
        if chosen_strategy not in {"robust", "legacy"}:
            chosen_strategy = "robust"

        def _resolve_target_coords():
            target_lat = None
            target_lng = None
            if query_addr:
                try:
                    geocode_results = self._gmaps_client.geocode(query_addr, language="zh-TW", region="tw")
                    if geocode_results:
                        tloc = geocode_results[0].get("geometry", {}).get("location", {})
                        target_lat = tloc.get("lat")
                        target_lng = tloc.get("lng")
                        print(f"target geocode from address: lat={target_lat}, lng={target_lng}")
                except Exception as ge_err:
                    print(f"target geocode skipped: {ge_err}")
            return target_lat, target_lng

        def _finalize_with_new_places(candidates, target_lat, target_lng, log_prefix):
            def score_rows(rows):
                decorated = []
                for row in rows:
                    item = dict(row)
                    location = item.get("geometry", {}).get("location", {})
                    item["address_score"] = self._string_similarity(query_addr, item.get("formatted_address", ""))
                    item["house_number_score"] = self._address_number_score(query_addr, item.get("formatted_address", ""))
                    item["distance_score"] = self._distance_score(
                        target_lat, target_lng, location.get("lat"), location.get("lng")
                    )
                    decorated.append(item)
                return rank_candidates(query_shop, query_addr, decorated)

            def score_summary(rows):
                return [
                    {
                        "candidate_id": row.get("candidate_id"),
                        "place_id": row.get("place_id"),
                        "name": row.get("name"),
                        "score": row.get("score"),
                        "score_components": row.get("score_components") or {},
                    }
                    for row in rows
                ]

            def source_only(status, source, ranked_rows=None, arbitration=None):
                result["shop_name"] = query_shop or "Unknown"
                result["google_address"] = "Unknown"
                result["rating"] = "不知道"
                result["gmap_link"] = self._build_gmap_link_by_query(self._compose_store_query(query_shop, query_addr))
                result["_google_match_status"] = status
                result["_match_source"] = source
                result["_match_confidence"] = 0.0
                result["_match_scores"] = score_summary(ranked_rows or [])
                result["_match_reason_codes"] = [status]
                result["_arbitration"] = arbitration or {}
                return result

            def apply_selected(top, source, confidence=None, reason_codes=None, arbitration=None):
                detail = top.get("_detail") if isinstance(top.get("_detail"), dict) else {}
                place_id = top.get("place_id")
                result["_selected_place_id"] = place_id
                result["_google_match_status"] = "selected"
                result["_match_source"] = source
                result["_match_confidence"] = round(float(top.get("score", 0.0) if confidence is None else confidence), 4)
                result["_match_score"] = round(float(top.get("score", 0.0)), 4)
                components = top.get("score_components") or {}
                result["_match_name_sim"] = components.get("name", 0.0)
                result["_match_addr_sim"] = components.get("address", 0.0)
                result["_match_scores"] = score_summary(final_ranked)
                result["_match_reason_codes"] = list(reason_codes or [])
                result["_arbitration"] = arbitration or {}
                if top.get("name"):
                    result["shop_name"] = str(top.get("name")).strip()
                if top.get("formatted_address"):
                    result["google_address"] = str(top.get("formatted_address")).strip()
                if top.get("rating") is not None:
                    result["rating"] = str(top.get("rating"))
                if top.get("rating_count") is not None:
                    result["rating_count"] = top.get("rating_count")
                    result["userRatingCount"] = top.get("rating_count")
                result["primary_type"] = str(top.get("primary_type") or "").strip()
                result["types"] = list(top.get("types") or [])
                location = top.get("geometry", {}).get("location", {})
                if location.get("lat") is not None and location.get("lng") is not None:
                    result["latitude"] = str(location.get("lat"))
                    result["longitude"] = str(location.get("lng"))
                result["gmap_link"] = top.get("googleMapsUri") or (
                    self._build_gmap_place_link(place_id) if place_id else result.get("gmap_link")
                )
                if detail:
                    good, bad = self._extract_good_bad_review(detail.get("reviews", []))
                    result["good_review"] = good
                    result["bad_review"] = bad
                    summary, summary_source, disclosure = self._extract_google_gemini_summary(detail)
                    result["google_gemini_summary"] = summary
                    result["google_gemini_summary_source"] = summary_source
                    result["google_gemini_disclosure"] = disclosure
                    result["reservation_info"] = self._extract_reservation_info_from_new_detail(detail)
                    opening_raw, opening_structured, opening_text = self._normalize_opening_hours_detail(detail)
                    if opening_raw is not None:
                        result["opening_hours_raw"] = opening_raw
                    if opening_structured is not None:
                        result["opening_hours_structured"] = opening_structured
                    if opening_text:
                        result["opening_hours_text"] = opening_text
                return result

            if not candidates:
                return source_only("no_candidates", "source_only")

            preliminary = score_rows(list(candidates)[:8])
            detailed = []
            for row in preliminary[:5]:
                item = dict(row)
                detail = {}
                if item.get("place_id"):
                    try:
                        detail = self._places_new_details(item["place_id"]) or {}
                    except Exception as detail_err:
                        print(f"places(new) details fetch failed: {detail_err}")
                if detail:
                    detail_item = self._candidate_from_places_new(detail)
                    for key, value in detail_item.items():
                        if value not in (None, "", []):
                            item[key] = value
                item["_detail"] = detail
                detailed.append(item)

            final_ranked = score_rows(detailed)
            for index, row in enumerate(final_ranked, start=1):
                print(
                    f"{log_prefix}[{index}] candidate_id={row['candidate_id']} name={row.get('name')} "
                    f"place_id={row.get('place_id')} score={row.get('score')}"
                )
            if not final_ranked:
                return source_only("no_candidates", "source_only")

            try:
                high_threshold = float(os.getenv("GOOGLE_MATCH_HIGH_THRESHOLD", "0.72"))
            except (TypeError, ValueError):
                high_threshold = 0.72
            try:
                clear_margin = float(os.getenv("GOOGLE_MATCH_CLEAR_MARGIN", "0.18"))
            except (TypeError, ValueError):
                clear_margin = 0.18
            route = route_ranked_candidates(final_ranked, high_threshold=high_threshold, clear_margin=clear_margin)
            if route["action"] == "select":
                selected = next(row for row in final_ranked if row["candidate_id"] == route["candidate_id"])
                source = {
                    "single_candidate": "deterministic_single_candidate",
                    "high_score": "deterministic_high_score",
                    "clear_margin": "deterministic_clear_margin",
                }.get(route["reason"], "deterministic")
                return apply_selected(selected, source, reason_codes=[route["reason"]])

            mode = str(os.getenv("GOOGLE_MATCH_LLM_MODE", "off")).strip().lower()
            if mode not in {"off", "shadow", "active"}:
                mode = "off"
            arbitration = {}
            if mode in {"shadow", "active"} and isinstance(match_context, dict):
                try:
                    arbitration = HugginManager().arbitrate_google_candidates(
                        {"instagram": match_context, "candidates": final_ranked},
                        line_user_id=str(match_context.get("line_user_id") or ""),
                        timeout_seconds=os.getenv("AI_REQUEST_TIMEOUT_SECONDS", "10"),
                    )
                except Exception as arbitration_err:
                    arbitration = {"decision": "invalid", "reason": type(arbitration_err).__name__}
                    print(f"google match arbitration failed: {type(arbitration_err).__name__}: {arbitration_err}")

            if mode == "active" and arbitration.get("decision") == "none":
                return source_only("llm_rejected_all", "llm_none", final_ranked, arbitration)
            if (mode == "active" and arbitration.get("decision") == "candidate"
                    and float(arbitration.get("confidence") or 0.0) >= 0.75):
                selected = next(
                    (row for row in final_ranked if row["candidate_id"] == arbitration.get("candidate_id")),
                    None,
                )
                if selected is not None:
                    return apply_selected(
                        selected,
                        "llm_candidate",
                        confidence=arbitration.get("confidence", 0.0),
                        reason_codes=arbitration.get("reason_codes") or [],
                        arbitration=arbitration,
                    )
            return source_only("ambiguous_candidates", "unverified", final_ranked, arbitration)

        def run_current_flow():
            target_lat, target_lng = _resolve_target_coords()

            places_query = query_shop
            if query_shop and query_addr:
                city_hint = query_addr[:3]
                places_query = f"{query_shop} {city_hint}"
            final_query = places_query or query
            print(f"google places(new/legacy-mode) query={final_query}")

            places_new = self._places_new_text_search(final_query, max_count=8)
            candidates = [self._candidate_from_places_new(p) for p in places_new]
            print(f"google places(new/legacy-mode) candidates count={len(candidates)}")
            _finalize_with_new_places(candidates, target_lat, target_lng, "new-candidate")
            print(f"enrich_restaurant_with_google done(new/legacy-mode): {result}")
            return result

        def run_robust_flow():
            target_lat, target_lng = _resolve_target_coords()

            if query_shop and query_addr:
                print("google places(new/robust) mode=name+address")
                location_bias = None
                if target_lat is not None and target_lng is not None:
                    location_bias = {
                        "circle": {
                            "center": {"latitude": target_lat, "longitude": target_lng},
                            "radius": 2500.0,
                        }
                    }
                places_new = self._places_new_text_search(query_shop, max_count=8, location_bias=location_bias)
                if not places_new:
                    fallback_query = f"{query_shop} {query_addr}"
                    print(f"robust fallback query={fallback_query}")
                    places_new = self._places_new_text_search(fallback_query, max_count=8)
            elif query_shop:
                print("google places(new/robust) mode=name-only")
                places_new = self._places_new_text_search(query_shop, max_count=8)
            else:
                print("google places(new/robust) mode=address-only")
                places_new = self._places_new_text_search(query_addr, max_count=8)

            candidates = [self._candidate_from_places_new(p) for p in places_new]
            print(f"google places(new/robust) candidates count={len(candidates)}")
            _finalize_with_new_places(candidates, target_lat, target_lng, "robust-candidate")
            print(f"enrich_restaurant_with_google done(new/robust): {result}")
            return result

        def run_legacy_flow():
            target_lat = None
            target_lng = None
            if query_addr:
                try:
                    geocode_results = self._gmaps_client.geocode(query_addr, language="zh-TW", region="tw")
                    if geocode_results:
                        tloc = geocode_results[0].get("geometry", {}).get("location", {})
                        target_lat = tloc.get("lat")
                        target_lng = tloc.get("lng")
                        print(f"target geocode from address: lat={target_lat}, lng={target_lng}")
                except Exception as ge_err:
                    print(f"target geocode skipped: {ge_err}")

            places_query = query_shop
            if query_shop and query_addr:
                city_hint = query_addr[:3]
                places_query = f"{query_shop} {city_hint}"
            print(f"google places query={places_query or query}")
            places_result = self._gmaps_client.places(query=places_query or query, language="zh-TW")
            candidates = places_result.get("results", []) if isinstance(places_result, dict) else []
            print(f"google places candidates count={len(candidates)}")
            if not candidates:
                geocode_results = self._gmaps_client.geocode(query_addr or query, language="zh-TW", region="tw")
                if geocode_results:
                    loc = geocode_results[0]["geometry"]["location"]
                    result["latitude"] = str(loc.get("lat", "Unknown"))
                    result["longitude"] = str(loc.get("lng", "Unknown"))
                    result["gmap_link"] = self._build_gmap_link(result["latitude"], result["longitude"])
                    result["google_address"] = geocode_results[0].get("formatted_address", result["google_address"])
                print(f"no place candidates, fallback geocode result={result}")
                return result

            for idx, cand in enumerate(candidates[:8], start=1):
                cname = cand.get("name", "")
                caddr = cand.get("formatted_address", "")
                loc = cand.get("geometry", {}).get("location", {})
                c_lat = loc.get("lat")
                c_lng = loc.get("lng")
                name_sim = self._string_similarity(query_shop, cname)
                addr_sim = self._string_similarity(query_addr, caddr)
                dist_sim = self._distance_score(target_lat, target_lng, c_lat, c_lng)
                score = 0.50 * name_sim + 0.35 * addr_sim + 0.15 * dist_sim
                print(
                    f"candidate[{idx}] name={cname} addr={caddr} "
                    f"name_sim={name_sim:.3f} addr_sim={addr_sim:.3f} dist_sim={dist_sim:.3f} score={score:.3f}"
                )

            top = self._pick_best_candidate(
                candidates=candidates[:8],
                shop_name=query_shop,
                address=query_addr,
                target_lat=target_lat,
                target_lng=target_lng,
            ) or candidates[0]
            print(
                "selected candidate: "
                f"name={top.get('name')} place_id={top.get('place_id')} addr={top.get('formatted_address')}"
            )
            if top.get("name"):
                result["shop_name"] = str(top.get("name")).strip()

            location = top.get("geometry", {}).get("location", {})
            lat = location.get("lat")
            lng = location.get("lng")
            place_id = top.get("place_id")

            if lat is not None and lng is not None:
                result["latitude"] = str(lat)
                result["longitude"] = str(lng)
                result["gmap_link"] = self._build_gmap_link(result["latitude"], result["longitude"], place_id=place_id)
            if top.get("formatted_address"):
                result["google_address"] = top.get("formatted_address")

            if top.get("rating") is not None:
                result["rating"] = str(top.get("rating"))

            if place_id:
                detail = self._gmaps_client.place(place_id=place_id, language="zh-TW")
                detail_result = detail.get("result", {}) if isinstance(detail, dict) else {}
                if detail_result.get("name"):
                    result["shop_name"] = str(detail_result.get("name")).strip()
                if detail_result.get("url"):
                    result["gmap_link"] = detail_result["url"]
                if detail_result.get("formatted_address"):
                    result["google_address"] = detail_result["formatted_address"]
                if detail_result.get("rating") is not None:
                    result["rating"] = str(detail_result.get("rating"))
                dloc = detail_result.get("geometry", {}).get("location", {})
                if dloc.get("lat") is not None and dloc.get("lng") is not None:
                    result["latitude"] = str(dloc.get("lat"))
                    result["longitude"] = str(dloc.get("lng"))
                good, bad = self._extract_good_bad_review(detail_result.get("reviews", []))
                result["good_review"] = good
                result["bad_review"] = bad
                phone = self._normalize_phone_compact(
                    detail_result.get("formatted_phone_number")
                    or detail_result.get("international_phone_number")
                    or ""
                )
                website = str(detail_result.get("website") or "").strip()
                reservation_parts = []
                if phone:
                    reservation_parts.append(f"電話: {phone}")
                if website:
                    reservation_parts.append(f"官網: {website}")
                if reservation_parts:
                    result["reservation_info"] = "；".join(reservation_parts)
                print(
                    "place details: "
                    f"url={result['gmap_link']} google_address={result['google_address']} "
                    f"rating={result['rating']}"
                )

            print(f"enrich_restaurant_with_google done(legacy): {result}")
            return result

        try:
            if chosen_strategy == "legacy":
                primary_result = run_current_flow()
            else:
                primary_result = run_robust_flow()

            source_only_status = primary_result.get("_google_match_status") in {"no_candidates", "llm_rejected_all", "ambiguous_candidates"}
            if not source_only_status and (
                self._is_unknown(primary_result.get("latitude")) or self._is_unknown(primary_result.get("longitude"))
            ):
                primary_result = self._fallback_with_amap(primary_result, shop_name, address)
            review_target = primary_result.get("gmap_link")
            if self._is_unknown(review_target):
                review_target = self._compose_store_query(shop_name, address)
            if attach_super_bad:
                self._attach_super_bad_review(primary_result, review_target)
            return primary_result
        except Exception as err:
            err_text = str(err)
            print(f"Google enrichment error (primary flow={chosen_strategy}): {err_text}")
            if chosen_strategy != "legacy":
                try:
                    print("fallback to current(legacy) new-places flow")
                    fallback_result = run_current_flow()
                    review_target = fallback_result.get("gmap_link")
                    if self._is_unknown(review_target):
                        review_target = self._compose_store_query(shop_name, address)
                    if attach_super_bad:
                        self._attach_super_bad_review(fallback_result, review_target)
                    return fallback_result
                except Exception as current_err:
                    err_text = str(current_err)
                    print(f"Google enrichment error (current flow): {err_text}")
            use_legacy_fallback = os.getenv("GOOGLE_ENABLE_LEGACY_FALLBACK", "0") == "1"
            if use_legacy_fallback:
                try:
                    print("fallback to legacy googlemaps client flow")
                    return run_legacy_flow()
                except Exception as legacy_err:
                    err_text = str(legacy_err)
                    print(f"Google enrichment error (legacy flow): {err_text}")
            else:
                print("legacy fallback disabled (GOOGLE_ENABLE_LEGACY_FALLBACK != 1)")
            if "REQUEST_DENIED" in err_text and "referer restrictions" in err_text:
                print("Google API key issue: current key is browser(referer)-restricted, not server-side usable.")
            if "LegacyApiNotActivatedMapError" in err_text or "legacy API" in err_text:
                print("Google API issue: legacy places API not enabled; use Places API (New).")
            if "API not activated" in err_text or "not enabled" in err_text:
                print("Google API issue: required API is not enabled in GCP project.")
            if "expired" in err_text.lower():
                print("Google API key may be expired.")
            # Google找不到時，先嘗試高德（特別是中國大陸店家）。
            result = self._fallback_with_amap(result, shop_name, address)
            if not self._is_unknown(result.get("latitude")) and not self._is_unknown(result.get("longitude")):
                print(f"enrich_restaurant_with_google fallback result(amap): {result}")
                return result

            # When API key is referer-restricted for browser, backend calls are denied.
            # Try a no-key geocode fallback to reduce Unknown lat/lng.
            coords = self._fallback_geocode_nominatim(address or query)
            if coords:
                result["latitude"], result["longitude"] = coords
                result["gmap_link"] = self._build_gmap_link(result["latitude"], result["longitude"])
            else:
                store_query = self._compose_store_query(shop_name, address)
                if store_query:
                    result["gmap_link"] = self._build_gmap_link_by_query(store_query)
            print(f"enrich_restaurant_with_google fallback result: {result}")
            return result

    def __extract_coords_from_text(self, text):
        if not text:
            return None
        # Handle both "lat,lng" and possible spaces.
        m = re.search(r"(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)", text)
        if not m:
            return None
        return m.group(1), m.group(2)

    def __get_coords_from_tgos(self, driver, full_url):
        driver.get(full_url)
        time.sleep(5)

        # Old selector (kept), plus more resilient fallbacks.
        candidate_xpaths = [
            "//*[@id='map2DArea']/div[2]/div/div[2]",
            "//*[@id='map2DArea']//*[contains(text(),',')]",
            "//*[contains(text(),'緯度') or contains(text(),'經度')]",
        ]

        for xpath in candidate_xpaths:
            try:
                text = WebDriverWait(driver, 6).until(
                    EC.presence_of_element_located((By.XPATH, xpath))
                ).text
                coords = self.__extract_coords_from_text(text)
                if coords:
                    return coords
            except Exception:
                continue

        # Final fallback on full page source.
        source_coords = self.__extract_coords_from_text(driver.page_source)
        if source_coords:
            return source_coords

        raise RuntimeError("TGOS page did not expose coordinates")

    def __get_coords_from_google(self, address):
        if not self.google_maps_api_key:
            print("GOOGLE_MAPS_API_KEY is missing, skip Google fallback.")
            return "Unknown", "Unknown"
        try:
            client = googlemaps.Client(key=self.google_maps_api_key)
            results = client.geocode(address, language="zh-TW", region="tw")
            if not results:
                return "Unknown", "Unknown"
            loc = results[0]["geometry"]["location"]
            return str(loc["lat"]), str(loc["lng"])
        except Exception as err:
            print(f"Google geocode fallback error: {err}")
            return "Unknown", "Unknown"


    def get_lac_from_adress(self, address):
        # Use a breakpoint in the code line below to debug your script.
        print(f'Go to, {address}')  # Press Ctrl+F8 to toggle the breakpoint.
        opt = webdriver.ChromeOptions()
        opt.add_argument("--no-sandbox")
        opt.add_argument("--disable-dev-shm-usage")
        opt.add_argument("--disable-gpu")
        opt.add_argument('--headless')
        driver = webdriver.Chrome(options=opt)

        # 想要抓取資料的頁面網址
        try:
            # Open the URL
            print(self.tos_url)
            full_url = self.tos_url + str(address)
            print(full_url)
            latitude, longitude = self.__get_coords_from_tgos(driver, full_url)

            # 输出纬度和经度
            print("Latitude:", latitude)
            print("Longitude:", longitude)



            return latitude, longitude

        except Exception as e:
            print(f"Geo lookup error: {e}")
            print("Fallback to Google geocode.")
            return self.__get_coords_from_google(address)
        finally:
            try:
                driver.quit()
            except Exception:
                pass
            



    # def create_googlemap_link(self, latitude, longitude):
    #     return f"https://www.google.com/maps/@{latitude},{longitude},{self.map_zoom_level}z"

    def __create_google_maps_url(self, latitude, longitude):
        base_url = "https://www.google.com/maps"
        marker = f"@{latitude},{longitude}"
        return f"{base_url}?q={marker}"

        

    def __describe_shops(self, shops):
        descriptions = []  # 用於存儲所有商店的描述
        
        for shop in shops:
            map_url = self.__create_google_maps_url(shop['latitude'], shop['longtitude'])
            # 對每個商店的資訊進行格式化
            description = f"\"{shop['shop_name']}\"位於{shop['address']}。" \
                        f"總結：{shop['conclusion']} \n" \
                        f"推薦菜品包括：{shop['recomm_dish']}。\n" \
                        f"訂位電話：{shop['contact']}。\n"\
                        f"導航過去：{map_url}。\n\n" 
            descriptions.append(description)
    
        # 將所有描述合併成一段文字，每個描述之間用空行隔開
        return '\n\n'.join(descriptions)

    def find_near_shops(self, lat, lng, user_id):
        print("find_near_shops++++")
        db_manager = DatabaseManager(user_id)
        shops_results = db_manager.find_closest_shops(lat, lng)
        db_manager.close()

        description_text = self.__describe_shops(shops_results)
        print(description_text)
        return description_text

    def is_taiwan_administrative_area(self, input_str):
        # 定义台湾所有县级行政区列表，同时考虑“台”和“臺”的写法
        taiwan_areas = [
            "臺北市", "台北市", "新北市", "基隆市", "新竹市", "桃園市", "新竹縣", "宜蘭縣",
            "臺中市", "台中市", "苗栗縣", "彰化縣", "南投縣", "雲林縣",
            "高雄市", "臺南市", "台南市", "嘉義市", "嘉義縣", "屏東縣", "澎湖縣",
            "花蓮縣", "臺東縣", "台東縣",
            "金門縣", "連江縣"
        ]
        
        # 提取输入字符串的前三个字，考虑到输入字符串可能少于三个字符的情况
        first_three_chars = input_str[:3]
        
        # 检查前三个字是否在台湾县级行政区列表中
        return first_three_chars in taiwan_areas



if __name__ == "__main__":
    user_id = "U00000000000000000000000000000000"
    manager = GeoManager()
    # #lat, longt= manager.get_lac_from_adress("台北市萬華區西寧南路123號4樓(唐吉訶德樓上)")
    # describe_shops=manager.find_near_shops(lat=25.033964, lng=121.564468, user_id=user_id)
    # print(describe_shops)

    test_strings = ["台北市中正區", "臺南市安平區", "新北市板橋區", "花蓮縣", "桃園市中壢區", "金門縣金城鎮", "上海市浦东新区"]
    for test_str in test_strings:
        result = manager.is_taiwan_administrative_area(test_str)
        print(f"'{test_str}' 的前三个字 {'是' if result else '不是'}台湾的县级行政区")
