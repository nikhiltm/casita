"""Offline location-context enrichment: transit, risk, schools, grocery.

Uses committed extracts under src/casita/data/. Demo and tests never need
network access. Live `casita enrich` can call apply_context() after LLM work.

Transit / grocery / school walk minutes use Google Routes (via
walk.ensure_walk_minutes) when GOOGLE_MAPS_ROUTES_API_KEY is set; otherwise
haversine estimates. Nearest candidates are shortlisted by straight-line
distance, then ranked by routed walk time so hills/one-ways don't pick the
wrong stop.
"""
from __future__ import annotations

from pathlib import Path

from . import geo_join, walk
from .models import Listing
from .prefs import FIRE_RANK, QUAKE_RANK

DATA_DIR = Path(__file__).resolve().parent / "data"

ACCESS_KINDS_SF = frozenset({"bart", "muni_rail", "ferry", "caltrain"})
ACCESS_KINDS_MARIN = frozenset({"ferry"})

# Haversine shortlist size before Routes ranking (keeps matrix cost bounded).
_CANDIDATE_K = 3


def _topk_points(
    lat: float,
    lng: float,
    points: list[dict],
    kinds: frozenset[str] | None = None,
    *,
    k: int = _CANDIDATE_K,
) -> list[tuple[float, dict]]:
    scored: list[tuple[float, dict]] = []
    for p in points:
        if kinds is not None and p.get("kind") not in kinds:
            continue
        try:
            plat, plng = float(p["lat"]), float(p["lng"])
        except (KeyError, TypeError, ValueError):
            continue
        m = geo_join.haversine_m(lat, lng, plat, plng)
        scored.append((m, p))
    scored.sort(key=lambda t: t[0])
    return scored[:k]


def _nearest_point(lat: float, lng: float, points: list[dict], kinds: frozenset[str] | None = None):
    top = _topk_points(lat, lng, points, kinds, k=1)
    if not top:
        return None, None
    return top[0][1], top[0][0]


def _zone_severity(lat: float, lng: float, features: list[dict], rank: dict[str, int], default: str) -> str:
    best = default
    best_rank = rank.get(default, 0)
    for feat in features:
        geom = feat.get("geometry") or {}
        if not geo_join.point_in_polygon(lat, lng, geom):
            continue
        sev = (feat.get("properties") or {}).get("severity") or default
        r = rank.get(sev, 0)
        if r > best_rank:
            best = sev
            best_rank = r
    return best


def _mins_lookup(
    minutes: dict[tuple[float, float, float, float], int],
    lat: float,
    lng: float,
    dest: dict,
) -> int:
    key = (walk._rnd(lat), walk._rnd(lng), walk._rnd(float(dest["lat"])), walk._rnd(float(dest["lng"])))
    if key in minutes:
        return minutes[key]
    return geo_join.walk_minutes(lat, lng, float(dest["lat"]), float(dest["lng"]))


def _pick_by_walk(
    lat: float,
    lng: float,
    candidates: list[tuple[float, dict]],
    minutes: dict[tuple[float, float, float, float], int],
) -> tuple[dict, int] | None:
    best: tuple[dict, int] | None = None
    for _straight_m, p in candidates:
        mins = _mins_lookup(minutes, lat, lng, p)
        if best is None or mins < best[1]:
            best = (p, mins)
    return best


def enrich_listing(L: Listing, *, data_dir: Path | None = None) -> Listing:
    """Mutate listing with context fields; return the same listing."""
    enrich_listings([L], data_dir=data_dir)
    return L


def enrich_listings(listings: list[Listing], *, data_dir: Path | None = None) -> list[Listing]:
    root = data_dir or DATA_DIR
    stops = geo_join.load_json(root / "transit_stops.json")
    rails = geo_join.load_json(root / "rail_points.json")
    groceries = geo_join.load_json(root / "groceries.json")
    schools = geo_join.load_json(root / "schools.json")
    fire_feats = geo_join.load_geojson(root / "fire_zones.geojson")
    quake_feats = geo_join.load_geojson(root / "earthquake_zones.geojson")

    # Shortlist candidates, then resolve walk minutes in one Routes/cache batch.
    work: list[tuple[
        Listing,
        list[tuple[float, dict]],
        list[tuple[float, dict]],
        list[tuple[float, dict]],
    ]] = []
    pairs: list[tuple[float, float, float, float]] = []
    for L in listings:
        if L.lat is None or L.lng is None:
            continue
        lat, lng = float(L.lat), float(L.lng)
        kinds = ACCESS_KINDS_MARIN if geo_join.is_marin(lat, lng) else ACCESS_KINDS_SF
        transit_cands = _topk_points(lat, lng, stops, kinds)
        grocery_cands = _topk_points(lat, lng, groceries)
        school_cands = _topk_points(lat, lng, schools)
        work.append((L, transit_cands, grocery_cands, school_cands))
        for _m, p in transit_cands + grocery_cands + school_cands:
            pairs.append((lat, lng, float(p["lat"]), float(p["lng"])))

    minutes = walk.ensure_walk_minutes(pairs, mode="walk")

    for L, transit_cands, grocery_cands, school_cands in work:
        lat, lng = float(L.lat), float(L.lng)

        best_transit = _pick_by_walk(lat, lng, transit_cands, minutes)
        if best_transit is not None:
            stop, walk_min = best_transit
            L.transit_walk_min = walk_min
            L.nearest_transit_kind = stop.get("kind")
            L.nearest_transit_name = stop.get("name")

        _, rail_m = _nearest_point(lat, lng, rails)
        if rail_m is not None:
            L.nearest_rail_m = int(round(rail_m))

        best_grocery = _pick_by_walk(lat, lng, grocery_cands, minutes)
        if best_grocery is not None:
            grocery, walk_min = best_grocery
            L.grocery_walk_min = walk_min
            L.nearest_grocery_name = grocery.get("name")

        best_school = _pick_by_walk(lat, lng, school_cands, minutes)
        if best_school is not None:
            school, walk_min = best_school
            L.school_walk_min = walk_min
            L.school_label = school.get("name")
            if school.get("rating") is not None:
                L.school_rating = float(school["rating"])

        L.fire_hazard = _zone_severity(lat, lng, fire_feats, FIRE_RANK, "none")
        L.earthquake_hazard = _zone_severity(lat, lng, quake_feats, QUAKE_RANK, "lower")
        L.flood_hazard = None  # Flood risk intentionally omitted from the product.

    return listings
