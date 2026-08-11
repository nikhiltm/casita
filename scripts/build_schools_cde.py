#!/usr/bin/env python3
"""Build schools.json from California School Dashboard + CDE school directory.

Composite Casita score (≈2–10): map each Dashboard performance color to points
and average the first four indicators that have a color:

  ELA, Math, English Learner Progress, Graduation Rate

Color → points (CDE: 1=Red … 5=Blue):
  1→2, 2→4, 3→6, 4→8, 5→10  (0 / missing skipped)

Coords come from the public school directory (SF + Marin, Active).
No API key. Output is cached under src/casita/data/ for offline demo joins.

Usage:
  uv run python scripts/build_schools_cde.py
  uv run python scripts/backfill_context.py
"""
from __future__ import annotations

import csv
import io
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "casita" / "data"

UA = "casita-cde-schools/0.1 (personal rental tool; offline extract builder)"
COUNTIES = {"San Francisco", "Marin"}
YEAR = 2025

# Dashboard research-file downloads (tab-separated).
# Most indicators use studentgroup=ALL; EL Progress reports EL / LTEL only.
INDICATORS = [
    ("ela", f"https://www3.cde.ca.gov/researchfiles/cadashboard/eladownload{YEAR}.txt", ("ALL",)),
    ("math", f"https://www3.cde.ca.gov/researchfiles/cadashboard/mathdownload{YEAR}.txt", ("ALL",)),
    ("elp", f"https://www3.cde.ca.gov/researchfiles/cadashboard/elpidownload{YEAR}.txt", ("EL", "LTEL")),
    ("grad", f"https://www3.cde.ca.gov/researchfiles/cadashboard/graddownload{YEAR}.txt", ("ALL",)),
]

DIRECTORY_URL = "https://www.cde.ca.gov/schooldirectory/report?rid=dl1&tp=txt"

RATING_NOTE = (
    f"Casita school score from CDE Dashboard {YEAR} colors "
    "(ELA, Math, EL Progress, Graduation); Blue=10 … Red=2; "
    "mean of indicators with a performance color. Not GreatSchools."
)


def _get(url: str, timeout: int = 300) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _color_to_points(color_raw: str | None) -> float | None:
    try:
        c = int(str(color_raw or "").strip())
    except ValueError:
        return None
    if c < 1 or c > 5:
        return None
    return float(c * 2)  # 2, 4, 6, 8, 10


def _norm_cds(raw: str | None) -> str:
    s = "".join(ch for ch in str(raw or "") if ch.isdigit())
    return s.zfill(14) if s else ""


def load_directory() -> dict[str, dict]:
    print("Downloading CDE school directory…")
    text = _decode(_get(DIRECTORY_URL))
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    schools: dict[str, dict] = {}
    for row in reader:
        if (row.get("County") or "").strip() not in COUNTIES:
            continue
        if (row.get("StatusType") or "").strip() != "Active":
            continue
        name = (row.get("School") or "").strip()
        if not name or name.lower() in {"no data", "n/a"}:
            continue
        cds = _norm_cds(row.get("CDSCode"))
        if not cds:
            continue
        try:
            lat = float(row["Latitude"])
            lng = float(row["Longitude"])
        except (KeyError, TypeError, ValueError):
            continue
        schools[cds] = {
            "cds": cds,
            "name": name,
            "lat": round(lat, 6),
            "lng": round(lng, 6),
            "county": (row.get("County") or "").strip(),
            "district": (row.get("District") or "").strip(),
            "city": (row.get("City") or "").strip(),
        }
    print(f"  {len(schools)} active SF/Marin schools with coordinates")
    return schools


def load_indicator_colors(url: str, label: str, student_groups: tuple[str, ...]) -> dict[str, float]:
    print(f"Downloading Dashboard {label}…")
    text = _decode(_get(url))
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    # Prefer earlier student_groups (e.g. EL before LTEL).
    rank = {g: i for i, g in enumerate(student_groups)}
    best: dict[str, tuple[int, float]] = {}
    for row in reader:
        if (row.get("rtype") or "").strip() != "S":
            continue
        sg = (row.get("studentgroup") or "").strip()
        if sg not in rank:
            continue
        if (row.get("countyname") or "").strip() not in COUNTIES:
            continue
        pts = _color_to_points(row.get("color"))
        if pts is None:
            continue
        cds = _norm_cds(row.get("cds"))
        if not cds:
            continue
        prev = best.get(cds)
        if prev is None or rank[sg] < prev[0]:
            best[cds] = (rank[sg], pts)
    out = {cds: pts for cds, (_r, pts) in best.items()}
    print(f"  {len(out)} schools with {label} color")
    return out


def build() -> list[dict]:
    directory = load_directory()
    by_indicator = {
        key: load_indicator_colors(url, key, groups)
        for key, url, groups in INDICATORS
    }

    rows: list[dict] = []
    scored = 0
    for cds, base in directory.items():
        indicators: dict[str, float | None] = {}
        points: list[float] = []
        for key, _url, _groups in INDICATORS:
            pts = by_indicator[key].get(cds)
            indicators[key] = pts
            if pts is not None:
                points.append(pts)
        rating = round(sum(points) / len(points), 1) if points else None
        if rating is not None:
            scored += 1
        rows.append({
            "id": f"cde-{cds}",
            "cds": cds,
            "name": base["name"],
            "lat": base["lat"],
            "lng": base["lng"],
            "county": base["county"],
            "district": base.get("district"),
            "rating": rating,
            "indicators": indicators,
            "source": f"cde:dashboard{YEAR}",
            "rating_note": RATING_NOTE,
        })

    rows.sort(key=lambda r: (r["name"].lower(), r["cds"]))
    print(f"Built {len(rows)} schools ({scored} with Casita/CDE score)")
    return rows


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    schools = build()
    if not schools:
        raise SystemExit("No schools built — check CDE download URLs / network.")
    path = OUT / "schools.json"
    path.write_text(json.dumps(schools, indent=2) + "\n")
    print(f"Wrote {path.relative_to(ROOT)}")

    meta_path = OUT / "SOURCES.json"
    meta: dict = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text())
        except Exception:
            meta = {}
    school_note = (
        f"School scores: Casita composite from CDE Dashboard {YEAR} "
        "(ELA / Math / EL Progress / Graduation colors → 2–10)."
    )
    notes = [
        n for n in list(meta.get("notes") or [])
        if "school" not in n.lower() and "flood" not in n.lower()
    ]
    notes.append(school_note)
    notes.append("Flood risk intentionally omitted.")
    meta["notes"] = notes
    meta["schools_cde"] = {
        "year": YEAR,
        "count": len(schools),
        "scored": sum(1 for s in schools if s.get("rating") is not None),
        "indicators": [k for k, _, _ in INDICATORS],
        "builder": "scripts/build_schools_cde.py",
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n")
    print("Updated SOURCES.json")
    print("Next: uv run python scripts/backfill_context.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
