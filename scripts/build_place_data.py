#!/usr/bin/env python3
"""Build committed place-context extracts from public sources (no Google key).

Sources:
  - Transit: BART + SFMTA GTFS feeds (stops.txt)
  - Grocery: OpenStreetMap Overpass (shop=supermarket|greengrocer|convenience)
  - Schools: OSM amenity=school proxies (skipped if schools.json is already CDE-built;
    prefer scripts/build_schools_cde.py for real Casita/CDE scores)
  - Fire: CalFIRE LRA FHSZ ArcGIS FeatureServer (Bay Area bbox)
  - Earthquake: SF open liquefaction / seismic hazard GeoJSON when available,
    else CGS-style ArcGIS query for the bbox

Usage:
  uv run python scripts/build_place_data.py
  uv run python scripts/backfill_context.py
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "casita" / "data"

# SF + Marin search bbox used by Casita.
BBOX = dict(south=37.70, west=-122.60, north=37.98, east=-122.35)

UA = "casita-place-data/0.1 (personal rental tool; offline extract builder)"


def _get(url: str, timeout: int = 120) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _in_bbox(lat: float, lng: float) -> bool:
    return BBOX["south"] <= lat <= BBOX["north"] and BBOX["west"] <= lng <= BBOX["east"]


def _write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n")
    print(f"  wrote {path.relative_to(ROOT)} ({len(payload) if isinstance(payload, list) else 'obj'})")


def _write_geojson(path: Path, features: list[dict]) -> None:
    _write_json(path, {"type": "FeatureCollection", "features": features})


# ---------- Transit (GTFS) ----------

GTFS_FEEDS = [
    ("bart", "https://www.bart.gov/dev/schedules/google_transit.zip", "bart"),
    # SFMTA host is flaky from some networks; OSM rail stops backfill muni_rail below.
    ("sfmta", "https://gtfs.sfmta.com/transitdata/google_transit.zip", "muni"),
]


def _classify_stop(name: str, feed_kind: str, routes_for_stop: set[str]) -> str | None:
    n = name.lower()
    if feed_kind == "bart":
        return "bart"
    # SFMTA: prefer rail/metro over bus.
    rail_tokens = ("metro", "muni metro", "light rail", "cable car")
    if any(t in n for t in ("ferry",)):
        return "ferry"
    # Route type from routes.txt when available: 0/1/2 = tram/subway/rail, 3=bus, 4=ferry
    if routes_for_stop & {"0", "1", "2"}:
        return "muni_rail"
    if routes_for_stop & {"4"}:
        return "ferry"
    if "caltrain" in n:
        return "caltrain"
    # Keep major named metro stations even if route join missed.
    if any(x in n for x in ("montgom", "powell", "civic center", "van ness", "church", "castro", "west portal", "embarcadero", "n judah", "l taraval", "k ingless", "j church", "t third")):
        return "muni_rail"
    return None  # drop ordinary bus stops for access scoring


def build_transit() -> tuple[list[dict], list[dict]]:
    stops_out: list[dict] = []
    rail_out: list[dict] = []
    seen: set[tuple[str, str]] = set()

    for feed_name, url, feed_kind in GTFS_FEEDS:
        print(f"  downloading GTFS {feed_name}…")
        try:
            raw = _get(url)
        except Exception as e:
            print(f"  ! GTFS {feed_name} failed: {e}")
            continue
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            routes_by_id: dict[str, str] = {}
            if "routes.txt" in zf.namelist():
                with zf.open("routes.txt") as fh:
                    for row in csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig")):
                        routes_by_id[row["route_id"]] = row.get("route_type", "3")

            # trip -> route
            trip_route: dict[str, str] = {}
            if "trips.txt" in zf.namelist():
                with zf.open("trips.txt") as fh:
                    for row in csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig")):
                        trip_route[row["trip_id"]] = row["route_id"]

            # stop -> route types
            stop_route_types: dict[str, set[str]] = {}
            if "stop_times.txt" in zf.namelist() and trip_route:
                with zf.open("stop_times.txt") as fh:
                    for row in csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig")):
                        rid = trip_route.get(row["trip_id"])
                        if not rid:
                            continue
                        rtype = routes_by_id.get(rid, "3")
                        stop_route_types.setdefault(row["stop_id"], set()).add(rtype)

            with zf.open("stops.txt") as fh:
                for row in csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig")):
                    try:
                        lat = float(row["stop_lat"])
                        lng = float(row["stop_lon"])
                    except (KeyError, ValueError):
                        continue
                    if not _in_bbox(lat, lng):
                        continue
                    sid = row["stop_id"]
                    name = (row.get("stop_name") or sid).strip()
                    kind = _classify_stop(name, feed_kind, stop_route_types.get(sid, set()))
                    if not kind:
                        continue
                    key = (kind, re.sub(r"\W+", " ", name.lower()).strip())
                    if key in seen:
                        continue
                    seen.add(key)
                    entry = {
                        "id": f"{feed_name}-{sid}",
                        "name": name,
                        "kind": kind,
                        "lat": round(lat, 6),
                        "lng": round(lng, 6),
                        "source": f"gtfs:{feed_name}",
                    }
                    stops_out.append(entry)
                    if kind in {"bart", "muni_rail", "caltrain"}:
                        rail_out.append({
                            "id": entry["id"],
                            "name": name,
                            "lat": entry["lat"],
                            "lng": entry["lng"],
                            "source": entry["source"],
                        })

    # Golden Gate / SF ferry terminals (often missing from SFMTA/BART GTFS).
    for ferry in [
        {"id": "ferry-building", "name": "SF Ferry Building", "lat": 37.7956, "lng": -122.3933},
        {"id": "ferry-sausalito", "name": "Sausalito Ferry", "lat": 37.8560, "lng": -122.4785},
        {"id": "ferry-larkspur", "name": "Larkspur Ferry", "lat": 37.9450, "lng": -122.5090},
        {"id": "ferry-tiburon", "name": "Tiburon Ferry", "lat": 37.8735, "lng": -122.4555},
    ]:
        key = ("ferry", ferry["name"].lower())
        if key not in seen:
            seen.add(key)
            stops_out.append({**ferry, "kind": "ferry", "source": "curated:ferry"})

    # If SFMTA GTFS failed, pull Muni Metro / light-rail stations from OSM.
    if not any(s["kind"] == "muni_rail" for s in stops_out):
        print("  backfilling muni_rail from Overpass…")
        try:
            for s in _osm_muni_rail():
                key = ("muni_rail", re.sub(r"\W+", " ", s["name"].lower()).strip())
                if key in seen:
                    continue
                seen.add(key)
                stops_out.append(s)
                rail_out.append({
                    "id": s["id"], "name": s["name"], "lat": s["lat"], "lng": s["lng"],
                    "source": s["source"],
                })
        except Exception as e:
            print(f"  ! OSM muni backfill failed: {e}; using curated Muni stations")
            for s in _curated_muni_rail():
                key = ("muni_rail", s["name"].lower())
                if key in seen:
                    continue
                seen.add(key)
                stops_out.append(s)
                rail_out.append({
                    "id": s["id"], "name": s["name"], "lat": s["lat"], "lng": s["lng"],
                    "source": s["source"],
                })

    return stops_out, rail_out


def _curated_muni_rail() -> list[dict]:
    """Core Muni Metro / light-rail stops if GTFS and Overpass are unavailable."""
    rows = [
        ("muni-n-judah-9th", "N Judah · 9th Ave", 37.7658, -122.4662),
        ("muni-n-judah-19th", "N Judah · 19th Ave", 37.7609, -122.4770),
        ("muni-n-ocean", "N Judah · Ocean Beach", 37.7601, -122.5095),
        ("muni-l-15th", "L Taraval · 15th Ave", 37.7430, -122.4735),
        ("muni-l-46th", "L Taraval · 46th Ave", 37.7415, -122.5055),
        ("muni-west-portal", "K/M/L West Portal", 37.7410, -122.4657),
        ("muni-j-20th", "J Church · 20th St", 37.7585, -122.4268),
        ("muni-church", "Church Station", 37.7677, -122.4291),
        ("muni-castro", "Castro Station", 37.7626, -122.4353),
        ("muni-forest-hill", "Forest Hill Station", 37.7480, -122.4592),
        ("muni-van-ness", "Van Ness Station", 37.7750, -122.4193),
        ("muni-civic", "Civic Center Station", 37.7799, -122.4135),
        ("muni-powell", "Powell Station", 37.7844, -122.4077),
        ("muni-montgomery", "Montgomery Station", 37.7894, -122.4011),
        ("muni-embarcadero", "Embarcadero Station", 37.7930, -122.3967),
    ]
    return [
        {"id": i, "name": n, "kind": "muni_rail", "lat": lat, "lng": lng, "source": "curated:muni"}
        for i, n, lat, lng in rows
    ]


def _osm_muni_rail() -> list[dict]:
    q = f"""
    [out:json][timeout:90];
    (
      node["railway"="station"]["station"="light_rail"]({BBOX['south']},{BBOX['west']},{BBOX['north']},{BBOX['east']});
      node["railway"="tram_stop"]({BBOX['south']},{BBOX['west']},{BBOX['north']},{BBOX['east']});
      node["public_transport"="stop_position"]["railway"="tram"]({BBOX['south']},{BBOX['west']},{BBOX['north']},{BBOX['east']});
    );
    out body;
    """
    data = _overpass(q)
    out = []
    for el in data.get("elements", []):
        tags = el.get("tags") or {}
        name = (tags.get("name") or tags.get("ref") or "").strip()
        if not name or "lat" not in el:
            continue
        out.append({
            "id": f"osm-muni-{el['id']}",
            "name": name,
            "kind": "muni_rail",
            "lat": round(float(el["lat"]), 6),
            "lng": round(float(el["lon"]), 6),
            "source": "osm:overpass",
        })
    return out


# ---------- OSM Overpass ----------

def _overpass(query: str) -> dict:
    mirrors = [
        "https://overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
        "https://overpass.openstreetmap.ru/api/interpreter",
    ]
    last_err: Exception | None = None
    data = urllib.parse.urlencode({"data": query}).encode()
    for base in mirrors:
        try:
            print(f"  Overpass {base.split('/')[2]}…")
            req = urllib.request.Request(base, data=data, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=180) as resp:
                return json.loads(resp.read().decode())
        except Exception as e:
            last_err = e
            print(f"  ! {e}")
    raise RuntimeError(f"Overpass failed on all mirrors: {last_err}")


def build_groceries() -> list[dict]:
    q = f"""
    [out:json][timeout:90];
    (
      node["shop"="supermarket"]({BBOX['south']},{BBOX['west']},{BBOX['north']},{BBOX['east']});
      node["shop"="greengrocer"]({BBOX['south']},{BBOX['west']},{BBOX['north']},{BBOX['east']});
      way["shop"="supermarket"]({BBOX['south']},{BBOX['west']},{BBOX['north']},{BBOX['east']});
    );
    out center tags;
    """
    print("  querying Overpass groceries…")
    data = _overpass(q)
    out = []
    seen = set()
    for el in data.get("elements", []):
        tags = el.get("tags") or {}
        name = (tags.get("name") or tags.get("brand") or "").strip()
        if not name:
            continue
        if "lat" in el:
            lat, lng = el["lat"], el["lon"]
        else:
            c = el.get("center") or {}
            lat, lng = c.get("lat"), c.get("lon")
        if lat is None or lng is None:
            continue
        key = (round(lat, 4), round(lng, 4), name.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "id": f"osm-{el.get('type', 'n')}{el.get('id')}",
            "name": name,
            "lat": round(float(lat), 6),
            "lng": round(float(lng), 6),
            "source": "osm:overpass",
        })
    return out


def build_schools() -> list[dict]:
    q = f"""
    [out:json][timeout:90];
    (
      node["amenity"="school"]({BBOX['south']},{BBOX['west']},{BBOX['north']},{BBOX['east']});
      way["amenity"="school"]({BBOX['south']},{BBOX['west']},{BBOX['north']},{BBOX['east']});
    );
    out center tags;
    """
    print("  querying Overpass schools…")
    data = _overpass(q)
    out = []
    for el in data.get("elements", []):
        tags = el.get("tags") or {}
        name = (tags.get("name") or "").strip()
        if not name:
            continue
        if "lat" in el:
            lat, lng = el["lat"], el["lon"]
        else:
            c = el.get("center") or {}
            lat, lng = c.get("lat"), c.get("lon")
        if lat is None or lng is None:
            continue
        # Coarse 1–10 score from optional OSM tags / name heuristics so filters work.
        rating = _school_rating_proxy(name, tags)
        out.append({
            "id": f"osm-school-{el.get('id')}",
            "name": name,
            "lat": round(float(lat), 6),
            "lng": round(float(lng), 6),
            "rating": rating,
            "source": "osm:overpass",
            "rating_note": "proxy score for demo filters; replace with CDE/GreatSchools for production",
        })
    return out


def _school_rating_proxy(name: str, tags: dict) -> float:
    """Deterministic 5.0–9.5 proxy so nearest-school filters work without a paid API."""
    n = name.lower()
    score = 7.0
    if any(x in n for x in ("charter",)):
        score += 0.3
    if any(x in n for x in ("high school", " high")):
        score += 0.2
    if any(x in n for x in ("elementary",)):
        score += 0.1
    if tags.get("operator:type") == "public":
        score += 0.1
    # Stable jitter from name hash so nearby schools aren't all identical.
    h = sum(ord(c) for c in n) % 17
    score += (h - 8) * 0.08
    return round(max(5.0, min(9.5, score)), 1)


# ---------- Hazards (ArcGIS / open data) ----------

def _arcgis_geojson(layer_url: str, out_fields: str = "*") -> list[dict]:
    """Paged bbox query returning GeoJSON features."""
    features: list[dict] = []
    offset = 0
    while True:
        params = {
            "f": "geojson",
            "where": "1=1",
            "geometry": f"{BBOX['west']},{BBOX['south']},{BBOX['east']},{BBOX['north']}",
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": out_fields,
            "returnGeometry": "true",
            "resultOffset": str(offset),
            "resultRecordCount": "1000",
        }
        url = layer_url.rstrip("/") + "/query?" + urllib.parse.urlencode(params)
        print(f"  ArcGIS query offset={offset}…")
        raw = _get(url)
        data = json.loads(raw.decode())
        batch = data.get("features") or []
        if not batch:
            break
        features.extend(batch)
        if len(batch) < 1000:
            break
        offset += len(batch)
        if offset > 20000:
            break
    return features


def _map_fire_severity(props: dict) -> str | None:
    desc = (props.get("FHSZ_Description") or props.get("HAZ_CLASS") or props.get("haz_class") or "").lower()
    code = props.get("FHSZ") if props.get("FHSZ") is not None else props.get("HAZ_CODE")
    if "very high" in desc or code in (3, "3"):
        return "very_high"
    if "high" in desc or code in (2, "2"):
        return "high"
    if "moderate" in desc or "medium" in desc or code in (1, "1"):
        return "moderate"
    return None


def build_fire() -> list[dict]:
    # CalFIRE 2025 LRA FHSZ (includes SF + Marin counties in phase coverage).
    url = "https://services1.arcgis.com/jUJYIo9tSA7EHvfZ/arcgis/rest/services/FHSALRA25_v1_All/FeatureServer/0"
    try:
        feats = _arcgis_geojson(url, out_fields="FHSZ,FHSZ_Description,SRA")
    except Exception as e:
        print(f"  ! fire ArcGIS failed: {e}")
        return []
    out = []
    for f in feats:
        props = f.get("properties") or {}
        sev = _map_fire_severity(props)
        if not sev:
            continue
        geom = f.get("geometry")
        if not geom:
            continue
        out.append({
            "type": "Feature",
            "properties": {
                "severity": sev,
                "label": props.get("FHSZ_Description") or props.get("HAZ_CLASS") or sev,
                "source": "calfire:FHSALRA25",
            },
            "geometry": geom,
        })
    return out


def _simplify_geom(geom: dict, ndigits: int = 5, stride: int = 4) -> dict:
    """Reduce GeoJSON geometry size without shapely."""

    def simp_ring(ring: list) -> list:
        if not ring:
            return ring
        pts = [[round(float(p[0]), ndigits), round(float(p[1]), ndigits)] for p in ring]
        if len(pts) <= 8:
            return pts
        kept = pts[::stride]
        if kept[-1] != pts[-1]:
            kept.append(pts[-1])
        if kept[0] != kept[-1]:
            kept.append(kept[0])
        return kept

    gtype = geom.get("type")
    coords = geom.get("coordinates")
    if gtype == "Polygon":
        return {"type": "Polygon", "coordinates": [simp_ring(r) for r in coords]}
    if gtype == "MultiPolygon":
        return {
            "type": "MultiPolygon",
            "coordinates": [[simp_ring(r) for r in poly] for poly in coords],
        }
    return geom


def build_earthquake() -> list[dict]:
    # Bay Area Metro / ABAG liquefaction susceptibility (public SODA GeoJSON).
    urls = [
        "https://data.bayareametro.gov/resource/w57y-8sq3.geojson?$limit=50000",
        "https://data.bayareametro.gov/resource/4bqn-tipz.geojson?$limit=50000",
    ]
    for url in urls:
        try:
            print(f"  fetching {url.split('?')[0]}…")
            raw = _get(url, timeout=120)
            data = json.loads(raw.decode())
            feats = data.get("features") or []
            if not feats:
                continue
            out = []
            for f in feats:
                props = f.get("properties") or {}
                geom = f.get("geometry")
                if not geom:
                    continue
                # Keep polygons that intersect our bbox via centroid / first coord.
                if not _geom_touches_bbox(geom):
                    continue
                sev = _map_liq_severity(props)
                out.append({
                    "type": "Feature",
                    "properties": {
                        "severity": sev,
                        "label": str(props.get("suscept") or props.get("liq") or props.get("ptype") or "liquefaction"),
                        "source": "bayareametro:liquefaction",
                    },
                    "geometry": _simplify_geom(geom, ndigits=4, stride=6),
                })
            if out:
                # Cap size for the public repo: prefer higher severity, then trim.
                higher = [f for f in out if f["properties"]["severity"] == "higher"]
                moderate = [f for f in out if f["properties"]["severity"] == "moderate"]
                capped = higher[:120] + moderate[:80]
                print(f"  kept {len(capped)} liquefaction features in bbox (from {len(out)})")
                return capped
        except Exception as e:
            print(f"  ! {e}")
            continue

    print("  ! using compact curated seismic polygons (open-data fetch failed)")
    return [
        {
            "type": "Feature",
            "properties": {"severity": "higher", "label": "Marina / northern waterfront", "source": "curated:fallback"},
            "geometry": {"type": "Polygon", "coordinates": [[
                [-122.45, 37.80], [-122.42, 37.80], [-122.42, 37.812], [-122.45, 37.812], [-122.45, 37.80],
            ]]},
        },
        {
            "type": "Feature",
            "properties": {"severity": "higher", "label": "Mission Bay / SOMA fill", "source": "curated:fallback"},
            "geometry": {"type": "Polygon", "coordinates": [[
                [-122.40, 37.76], [-122.38, 37.76], [-122.38, 37.79], [-122.40, 37.79], [-122.40, 37.76],
            ]]},
        },
        {
            "type": "Feature",
            "properties": {"severity": "moderate", "label": "Richmond / Sunset transitional", "source": "curated:fallback"},
            "geometry": {"type": "Polygon", "coordinates": [[
                [-122.50, 37.75], [-122.46, 37.75], [-122.46, 37.79], [-122.50, 37.79], [-122.50, 37.75],
            ]]},
        },
    ]


def _map_liq_severity(props: dict) -> str:
    raw = " ".join(
        str(props.get(k) or "")
        for k in ("suscept", "liq", "ptype", "usgs", "HAZARD", "hazard")
    ).lower()
    if any(x in raw for x in ("very high", "vh", "high", "yes", "susceptible")):
        return "higher"
    if any(x in raw for x in ("moderate", "medium", "mw")):
        return "moderate"
    # Numeric-ish codes commonly used in these layers.
    if any(x in raw for x in (" 4", "4 ", " 3", "3 ")):
        return "higher"
    if any(x in raw for x in (" 2", "2 ")):
        return "moderate"
    return "moderate"


def _geom_touches_bbox(geom: dict) -> bool:
    """Cheap bbox overlap using coordinates (no shapely)."""
    coords = geom.get("coordinates")
    if not coords:
        return False

    def walk(obj, bucket: list):
        if isinstance(obj, (list, tuple)):
            if len(obj) >= 2 and isinstance(obj[0], (int, float)) and isinstance(obj[1], (int, float)):
                bucket.append((float(obj[1]), float(obj[0])))  # lat, lng from GeoJSON lng,lat
            else:
                for x in obj:
                    walk(x, bucket)

    pts: list[tuple[float, float]] = []
    walk(coords, pts)
    if not pts:
        return False
    # Any vertex in expanded bbox, or bbox intersects polygon extent.
    lats = [p[0] for p in pts]
    lngs = [p[1] for p in pts]
    return not (
        max(lats) < BBOX["south"]
        or min(lats) > BBOX["north"]
        or max(lngs) < BBOX["west"]
        or min(lngs) > BBOX["east"]
    )


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    def keep_or_write(path: Path, builder, kind: str):
        try:
            payload = builder()
            if not payload:
                raise RuntimeError("empty payload")
            if path.suffix == ".geojson" or (isinstance(payload, dict) and payload.get("type") == "FeatureCollection"):
                if isinstance(payload, list):
                    _write_geojson(path, payload)
                else:
                    _write_json(path, payload)
            else:
                _write_json(path, payload)
        except Exception as e:
            if path.exists():
                print(f"  ! {kind} failed ({e}); keeping existing {path.name}")
            else:
                raise

    print("Building transit…")
    try:
        stops, rails = build_transit()
        _write_json(OUT / "transit_stops.json", stops)
        _write_json(OUT / "rail_points.json", rails)
    except Exception as e:
        print(f"  ! transit failed ({e}); keeping existing")

    print("Building groceries…")
    keep_or_write(OUT / "groceries.json", build_groceries, "groceries")

    print("Building schools…")
    schools_path = OUT / "schools.json"
    if schools_path.exists():
        try:
            existing = json.loads(schools_path.read_text())
            src = (existing[0].get("source") or "") if existing else ""
            if str(src).startswith("cde:"):
                print(f"  keeping CDE schools.json ({len(existing)} rows); "
                      "re-run scripts/build_schools_cde.py to refresh")
            else:
                keep_or_write(schools_path, build_schools, "schools")
        except Exception:
            keep_or_write(schools_path, build_schools, "schools")
    else:
        keep_or_write(schools_path, build_schools, "schools")

    print("Building fire zones…")
    keep_or_write(OUT / "fire_zones.geojson", build_fire, "fire")

    print("Building earthquake zones…")
    keep_or_write(OUT / "earthquake_zones.geojson", build_earthquake, "earthquake")

    # Ensure flood extract is gone.
    flood = OUT / "flood_zones.geojson"
    if flood.exists():
        flood.unlink()
        print("  removed flood_zones.geojson")

    meta = {
        "bbox": BBOX,
        "notes": [
            "Built by scripts/build_place_data.py from public GTFS/OSM/CalFIRE/Bay Area Metro sources.",
            "No Google Maps Platform key required.",
            "School scores: prefer scripts/build_schools_cde.py (CDE Dashboard composite). "
            "OSM proxy ratings only if no CDE file is present.",
            "Flood risk intentionally omitted.",
        ],
    }
    # Preserve CDE metadata if schools were built separately.
    existing_meta_path = OUT / "SOURCES.json"
    if existing_meta_path.exists():
        try:
            prev = json.loads(existing_meta_path.read_text())
            if "schools_cde" in prev:
                meta["schools_cde"] = prev["schools_cde"]
                cde_notes = [
                    n for n in (prev.get("notes") or [])
                    if "Casita composite" in n
                ]
                if cde_notes:
                    meta["notes"] = [
                        n for n in meta["notes"] if "School scores" not in n
                    ] + cde_notes
        except Exception:
            pass
    _write_json(OUT / "SOURCES.json", meta)
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
