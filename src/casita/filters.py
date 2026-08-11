"""Apply preference profiles: hard filters, then sort.

Server-side path used by CLI/render when CASITA_PREFS is set. The static index
UI mirrors the same rules client-side via data-* attrs + SEARCH_JS in html.py.
"""
from __future__ import annotations

from .models import Listing
from .prefs import DOG_RANK, FIRE_RANK, Prefs, QUAKE_RANK
from .rank import rank


def _dog_ok(L: Listing, prefs: Prefs) -> bool:
    if not prefs.dog_policy_min:
        return True
    need = DOG_RANK[prefs.dog_policy_min]
    have = DOG_RANK.get(L.dog_policy or "", -1)
    return have >= need


def _price_ok(L: Listing, prefs: Prefs) -> bool:
    if L.price is None:
        # Unknown price: keep unless a hard max is set (budget searches).
        return prefs.price.max is None
    if prefs.price.min is not None and L.price < prefs.price.min:
        return False
    if prefs.price.max is not None and L.price > prefs.price.max:
        return False
    return True


def _size_ok(L: Listing, prefs: Prefs) -> bool:
    if prefs.size.beds_min is not None:
        if L.beds is None or float(L.beds) < float(prefs.size.beds_min):
            return False
    if prefs.size.baths_min is not None:
        if L.baths is None or float(L.baths) < float(prefs.size.baths_min):
            return False
    return True


def _risk_ok(value: str | None, rule, rank_map: dict[str, int], default: str) -> bool:
    if rule.mode != "exclude":
        return True
    sev = value or default
    return rank_map.get(sev, 0) <= rank_map.get(rule.max_ok, 0)


def _near_ok(
    minutes: dict[str, int | None] | None,
    pairs: list[tuple[str, int | None]],
) -> bool:
    mins_map = minutes or {}
    for key, limit in pairs:
        if limit is not None:
            mins = mins_map.get(key)
            if mins is None or mins > limit:
                return False
    return True


def passes_prefs(
    L: Listing,
    prefs: Prefs,
    *,
    walk_minutes: dict[str, int | None] | None = None,
    drive_minutes: dict[str, int | None] | None = None,
) -> bool:
    """walk/drive_minutes optional keys: trail, beach, bakery."""
    if not _dog_ok(L, prefs):
        return False
    if not _price_ok(L, prefs):
        return False
    if not _size_ok(L, prefs):
        return False

    if not _near_ok(walk_minutes, [
        ("trail", prefs.near.trail_max_walk_min),
        ("beach", prefs.near.beach_max_walk_min),
        ("bakery", prefs.near.bakery_max_walk_min),
    ]):
        return False

    if not _near_ok(drive_minutes, [
        ("trail", prefs.near.trail_max_drive_min),
        ("beach", prefs.near.beach_max_drive_min),
        ("bakery", prefs.near.bakery_max_drive_min),
    ]):
        return False

    if prefs.near.grocery_max_walk_min is not None:
        if L.grocery_walk_min is None or L.grocery_walk_min > prefs.near.grocery_max_walk_min:
            return False

    access = prefs.transit.access
    if access.enabled and access.max_walk_min is not None:
        if L.transit_walk_min is None or L.transit_walk_min > access.max_walk_min:
            return False
        if access.kinds and L.nearest_transit_kind and L.nearest_transit_kind not in access.kinds:
            return False
        if access.kinds and not L.nearest_transit_kind:
            return False

    exposure = prefs.transit.exposure
    if exposure.enabled and exposure.min_rail_m is not None:
        if L.nearest_rail_m is None or L.nearest_rail_m < exposure.min_rail_m:
            return False

    if not _risk_ok(L.fire_hazard, prefs.risk.fire, FIRE_RANK, "none"):
        return False
    if not _risk_ok(L.earthquake_hazard, prefs.risk.earthquake, QUAKE_RANK, "lower"):
        return False

    if prefs.schools.min_rating is not None:
        if L.school_rating is None or L.school_rating < prefs.schools.min_rating:
            return False

    return True


def filter_listings(
    listings: list[Listing],
    prefs: Prefs,
    *,
    walk_minutes_for: dict[str, dict[str, int | None]] | None = None,
    drive_minutes_for: dict[str, dict[str, int | None]] | None = None,
) -> list[Listing]:
    walk_minutes_for = walk_minutes_for or {}
    drive_minutes_for = drive_minutes_for or {}
    return [
        L for L in listings
        if passes_prefs(
            L,
            prefs,
            walk_minutes=walk_minutes_for.get(L.key),
            drive_minutes=drive_minutes_for.get(L.key),
        )
    ]


def apply_prefs(
    listings: list[Listing],
    prefs: Prefs,
    *,
    walk_map: dict | None = None,
    status_map: dict[str, str] | None = None,
    vote_scores: dict[str, int] | None = None,
    walk_minutes_for: dict[str, dict[str, int | None]] | None = None,
    drive_minutes_for: dict[str, dict[str, int | None]] | None = None,
) -> list[Listing]:
    filtered = filter_listings(
        listings,
        prefs,
        walk_minutes_for=walk_minutes_for,
        drive_minutes_for=drive_minutes_for,
    )
    if prefs.price.sort == "asc":
        return sorted(filtered, key=lambda L: (L.price is None, L.price or 0, L.key))
    if prefs.price.sort == "desc":
        return sorted(filtered, key=lambda L: (L.price is None, -(L.price or 0), L.key))
    return rank(filtered, walk_map=walk_map, status_map=status_map, vote_scores=vote_scores)
