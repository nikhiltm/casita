#!/usr/bin/env python3
"""Fetch grocery places via Google Places API (New), then cache locally.

Requires GOOGLE_MAPS_PLACES_API_KEY (or legacy GOOGLE_MAPS_API_KEY) in the
environment or a repo-root .env file. Enable "Places API (New)" on the Cloud
project for this key.

By default this only refreshes groceries.json so it does not overwrite
Casita/CDE school scores from scripts/build_schools_cde.py.

Usage:
  cp .env.example .env   # set GOOGLE_MAPS_PLACES_API_KEY=...
  uv run python scripts/build_place_data_google.py
  uv run python scripts/backfill_context.py
  uv run casita demo

Optional (not recommended once CDE scores exist):
  uv run python scripts/build_place_data_google.py --schools

Transit / fire / seismic stay on scripts/build_place_data.py (GTFS/CalFIRE/etc.).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "casita" / "data"

# Same Casita search bbox as build_place_data.py
BBOX = dict(south=37.70, west=-122.60, north=37.98, east=-122.35)
GRID_STEP_DEG = 0.04  # ~4 km cells
RADIUS_M = 3500.0
MAX_PER_PAGE = 20


def _load_dotenv() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def _api_key() -> str:
    _load_dotenv()
    for name in ("GOOGLE_MAPS_PLACES_API_KEY", "GOOGLE_MAPS_API_KEY"):
        key = (os.environ.get(name) or "").strip()
        if key:
            return key
    raise SystemExit(
        "Missing GOOGLE_MAPS_PLACES_API_KEY (or legacy GOOGLE_MAPS_API_KEY).\n"
        "1) Create a key in Google Cloud (enable Places API New)\n"
        "2) cp .env.example .env and set GOOGLE_MAPS_PLACES_API_KEY=...\n"
        "3) Re-run this script"
    )


def _grid_centers() -> list[tuple[float, float]]:
    centers = []
    lat = BBOX["south"]
    while lat <= BBOX["north"]:
        lng = BBOX["west"]
        while lng <= BBOX["east"]:
            centers.append((round(lat, 5), round(lng, 5)))
            lng += GRID_STEP_DEG
        lat += GRID_STEP_DEG
    return centers


def _nearby(key: str, lat: float, lng: float, included_type: str) -> list[dict]:
    """Places API (New) searchNearby."""
    body = {
        "includedTypes": [included_type],
        "maxResultCount": MAX_PER_PAGE,
        "locationRestriction": {
            "circle": {
                "center": {"latitude": lat, "longitude": lng},
                "radius": RADIUS_M,
            }
        },
    }
    req = urllib.request.Request(
        "https://places.googleapis.com/v1/places:searchNearby",
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": key,
            "X-Goog-FieldMask": (
                "places.id,places.displayName,places.location,"
                "places.rating,places.userRatingCount,places.types"
            ),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        raise RuntimeError(f"Places HTTP {e.code}: {detail}") from e
    return list(data.get("places") or [])


def _collect(key: str, included_type: str, label: str) -> list[dict]:
    centers = _grid_centers()
    print(f"  {label}: {len(centers)} grid cells, type={included_type}")
    by_id: dict[str, dict] = {}
    for i, (lat, lng) in enumerate(centers, 1):
        try:
            places = _nearby(key, lat, lng, included_type)
        except Exception as e:
            print(f"  ! cell {i}/{len(centers)} ({lat},{lng}): {e}")
            time.sleep(1.0)
            continue
        for p in places:
            pid = p.get("id") or ""
            loc = p.get("location") or {}
            name = ((p.get("displayName") or {}).get("text") or "").strip()
            plat, plng = loc.get("latitude"), loc.get("longitude")
            if not pid or not name or plat is None or plng is None:
                continue
            if not (BBOX["south"] <= plat <= BBOX["north"] and BBOX["west"] <= plng <= BBOX["east"]):
                continue
            by_id[pid] = {
                "id": pid,
                "name": name,
                "lat": round(float(plat), 6),
                "lng": round(float(plng), 6),
                "google_rating": p.get("rating"),
                "user_rating_count": p.get("userRatingCount"),
                "types": p.get("types") or [],
                "source": "google:places_nearby",
            }
        if i % 5 == 0 or i == len(centers):
            print(f"    … {i}/{len(centers)} cells, {len(by_id)} unique")
        time.sleep(0.15)  # be gentle on quota
    return list(by_id.values())


def _to_groceries(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append({
            "id": r["id"],
            "name": r["name"],
            "lat": r["lat"],
            "lng": r["lng"],
            "source": r["source"],
            "google_rating": r.get("google_rating"),
        })
    out.sort(key=lambda x: x["name"].lower())
    return out


def _to_schools(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        g = r.get("google_rating")
        # Map Google 1–5 → ~2–10 for existing min_rating filters.
        rating = round(float(g) * 2, 1) if g is not None else None
        out.append({
            "id": r["id"],
            "name": r["name"],
            "lat": r["lat"],
            "lng": r["lng"],
            "rating": rating,
            "google_rating": g,
            "user_rating_count": r.get("user_rating_count"),
            "source": r["source"],
            "rating_note": "google_place_rating_x2; prefer scripts/build_schools_cde.py",
        })
    out.sort(key=lambda x: x["name"].lower())
    return out


def _write(path: Path, payload: list) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"  wrote {path.relative_to(ROOT)} ({len(payload)} rows)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--schools",
        action="store_true",
        help="Also overwrite schools.json with Google Place ratings (skips CDE scores)",
    )
    args = parser.parse_args()

    key = _api_key()
    OUT.mkdir(parents=True, exist_ok=True)

    print("Fetching supermarkets from Google Places…")
    groceries = _to_groceries(_collect(key, "supermarket", "supermarket"))
    print("Fetching grocery stores…")
    extra = _to_groceries(_collect(key, "grocery_store", "grocery_store"))
    by_id = {g["id"]: g for g in groceries}
    for g in extra:
        by_id.setdefault(g["id"], g)
    groceries = sorted(by_id.values(), key=lambda x: x["name"].lower())
    if not groceries:
        raise SystemExit("No groceries returned — check Places API (New) is enabled for this key.")
    _write(OUT / "groceries.json", groceries)

    schools_count = None
    if args.schools:
        print("Fetching schools from Google Places (--schools)…")
        schools = _to_schools(_collect(key, "school", "school"))
        if not schools:
            raise SystemExit("No schools returned — check Places API (New) is enabled for this key.")
        _write(OUT / "schools.json", schools)
        schools_count = len(schools)
    else:
        print("Skipping schools (use --schools to overwrite CDE scores).")

    meta_path = OUT / "SOURCES.json"
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text())
        except Exception:
            meta = {}
    meta["google_places"] = {
        "groceries": len(groceries),
        "schools": schools_count,
        "note": "Cached via scripts/build_place_data_google.py; demo reads files only.",
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n")
    print("Done. Next: uv run python scripts/backfill_context.py && uv run casita demo")
    return 0


if __name__ == "__main__":
    sys.exit(main())
