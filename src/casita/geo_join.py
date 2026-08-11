"""Lightweight geo helpers for offline enrichment (no GIS dependency)."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

EARTH_M_PER_DEG_LAT = 111_320.0
_WALK_SPEED_KMH = 4.5
_GRID_FACTOR = 1.30


def haversine_m(a_lat: float, a_lng: float, b_lat: float, b_lng: float) -> float:
    r = 6371000.0
    dlat = math.radians(b_lat - a_lat)
    dlng = math.radians(b_lng - a_lng)
    s = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(a_lat))
        * math.cos(math.radians(b_lat))
        * math.sin(dlng / 2) ** 2
    )
    return 2 * r * math.asin(math.sqrt(s))


def walk_minutes(a_lat: float, a_lng: float, b_lat: float, b_lng: float) -> int:
    km = (haversine_m(a_lat, a_lng, b_lat, b_lng) / 1000.0) * _GRID_FACTOR
    return max(1, round((km / _WALK_SPEED_KMH) * 60))


def point_in_ring(lat: float, lng: float, ring: list[list[float]]) -> bool:
    """Ray cast. ring vertices are [lng, lat] (GeoJSON order)."""
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        intersects = ((yi > lat) != (yj > lat)) and (
            lng < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-15) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def point_in_polygon(lat: float, lng: float, geometry: dict[str, Any]) -> bool:
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    if not coords:
        return False
    if gtype == "Polygon":
        if not point_in_ring(lat, lng, coords[0]):
            return False
        for hole in coords[1:]:
            if point_in_ring(lat, lng, hole):
                return False
        return True
    if gtype == "MultiPolygon":
        return any(point_in_polygon(lat, lng, {"type": "Polygon", "coordinates": poly}) for poly in coords)
    return False


def load_geojson(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text())
    if data.get("type") == "FeatureCollection":
        return list(data.get("features") or [])
    if data.get("type") == "Feature":
        return [data]
    return []


def load_json(path: Path) -> Any:
    return json.loads(path.read_text())


def is_marin(lat: float, lng: float) -> bool:
    """Rough Marin / north-of-Golden-Gate bbox used by Casita search geography."""
    return lat >= 37.84 and lng <= -122.45
