import math
import re
from typing import Any

import requests


OVERPASS_ENDPOINTS = [
    "https://overpass.deflock.org/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://overpass-api.de/api/interpreter",
]
SEARCH_RADIUS_STEPS = (500, 800, 1200)
MIN_RESULTS_BEFORE_EXPAND = 10


def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius_m = 6371000
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lon / 2) ** 2
    )
    return 2 * radius_m * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _format_walk_time(distance_m: float) -> str:
    if not isinstance(distance_m, (int, float)) or distance_m < 0:
        return "-"
    return f"步行約 {max(1, round(distance_m / 80))} 分鐘"


def _build_osm_query(lat: float, lng: float, radius: int, mode: str) -> str:
    clauses = []
    if mode in {"car", "all"}:
        clauses.extend(
            [
                f'node["amenity"="parking"](around:{radius},{lat},{lng});',
                f'way["amenity"="parking"](around:{radius},{lat},{lng});',
                f'relation["amenity"="parking"](around:{radius},{lat},{lng});',
            ]
        )
    if mode in {"moto", "all"}:
        clauses.extend(
            [
                f'node["amenity"="motorcycle_parking"](around:{radius},{lat},{lng});',
                f'way["amenity"="motorcycle_parking"](around:{radius},{lat},{lng});',
                f'relation["amenity"="motorcycle_parking"](around:{radius},{lat},{lng});',
                f'node["amenity"="parking"]["motorcycle"="yes"](around:{radius},{lat},{lng});',
                f'way["amenity"="parking"]["motorcycle"="yes"](around:{radius},{lat},{lng});',
                f'node["amenity"="parking"]["capacity:motorcycle"](around:{radius},{lat},{lng});',
                f'way["amenity"="parking"]["capacity:motorcycle"](around:{radius},{lat},{lng});',
            ]
        )
    return f"""
        [out:json][timeout:12];
        (
          {' '.join(clauses)}
        );
        out center tags;
    """


def _first_capacity(tags: dict[str, Any], patterns: list[re.Pattern[str]]) -> int | None:
    for key, value in tags.items():
        key_text = str(key or "").lower()
        if not any(pattern.search(key_text) for pattern in patterns):
            continue
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            continue
    return None


def _build_capacity_summary(tags: dict[str, Any]) -> str:
    total_capacity = _first_capacity(tags, [re.compile(r"^capacity$")])
    car_capacity = _first_capacity(
        tags,
        [
            re.compile(r"capacity.*car"),
            re.compile(r"car.*capacity"),
            re.compile(r"total.*car"),
            re.compile(r"car.*spaces"),
        ],
    ) or total_capacity
    moto_capacity = _first_capacity(
        tags,
        [
            re.compile(r"capacity.*motorcycle"),
            re.compile(r"motorcycle.*capacity"),
            re.compile(r"motorcycle.*spaces"),
            re.compile(r"capacity:motorcycle"),
        ],
    )

    pieces = []
    if car_capacity is not None:
        pieces.append(f"汽車約 {car_capacity} 格")
    if moto_capacity is not None:
        pieces.append(f"機車約 {moto_capacity} 格")
    return "｜".join(pieces)


def _vehicle_kinds(tags: dict[str, Any]) -> list[str]:
    is_moto = (
        tags.get("amenity") == "motorcycle_parking"
        or tags.get("motorcycle") == "yes"
        or tags.get("capacity:motorcycle") not in (None, "")
    )
    kinds = ["moto"] if is_moto else ["car"]
    if (tags.get("motorcycle") == "yes" or tags.get("capacity:motorcycle")) and "moto" not in kinds:
        kinds.append("moto")
    if tags.get("amenity") == "parking" and "car" not in kinds:
        kinds.append("car")
    return kinds


def _normalize_osm_element(element: dict[str, Any], restaurant_lat: float, restaurant_lng: float) -> dict[str, Any] | None:
    tags = element.get("tags") or {}
    lat = None
    lng = None
    if element.get("type") == "node":
        lat = element.get("lat")
        lng = element.get("lon")
    elif isinstance(element.get("center"), dict):
        lat = element["center"].get("lat")
        lng = element["center"].get("lon")
    try:
        lat = float(lat)
        lng = float(lng)
    except (TypeError, ValueError):
        return None

    distance = _haversine_meters(restaurant_lat, restaurant_lng, lat, lng)
    return {
        "id": f"osm-{element.get('type')}-{element.get('id')}",
        "name": str(tags.get("name") or tags.get("name:zh") or tags.get("operator") or "未命名停車點").strip(),
        "lat": lat,
        "lng": lng,
        "distance": distance,
        "walkTimeText": _format_walk_time(distance),
        "vehicleKinds": _vehicle_kinds(tags),
        "capacitySummary": _build_capacity_summary(tags),
        "address": str(tags.get("addr:full") or tags.get("address") or "").strip(),
        "tags": tags,
    }


def _fetch_lots_for_radius(lat: float, lng: float, radius: int, mode: str, limit: int) -> list[dict[str, Any]]:
    query = _build_osm_query(float(lat), float(lng), int(radius), str(mode or "all"))
    last_error = None
    for endpoint in OVERPASS_ENDPOINTS:
        try:
            response = requests.post(
                endpoint,
                headers={"Content-Type": "text/plain;charset=UTF-8"},
                data=query,
                timeout=15,
            )
            response.raise_for_status()
            payload = response.json()
            lots = [
                normalized
                for normalized in (
                    _normalize_osm_element(element, float(lat), float(lng))
                    for element in (payload.get("elements") or [])
                )
                if normalized is not None
            ]
            lots.sort(key=lambda item: item.get("distance", 0))
            return lots[: int(limit)]
        except Exception as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    return []


def fetch_nearby_parking_lots(lat: float, lng: float, radius: int = 500, mode: str = "all", limit: int = 24) -> list[dict[str, Any]]:
    requested_radius = int(radius)
    radius_steps = []
    for step in SEARCH_RADIUS_STEPS:
        if step >= requested_radius:
            radius_steps.append(step)
    if requested_radius not in radius_steps:
        radius_steps.insert(0, requested_radius)

    latest_lots = []
    for search_radius in radius_steps:
        latest_lots = _fetch_lots_for_radius(lat, lng, search_radius, mode, limit)
        if len(latest_lots) >= MIN_RESULTS_BEFORE_EXPAND:
            break
    return latest_lots
