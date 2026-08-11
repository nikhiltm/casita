"""Backfill location-context columns on the demo fixtures.

Usage:
  uv run python scripts/backfill_context.py

With GOOGLE_MAPS_ROUTES_API_KEY set (and CASITA_ROUTES_OFFLINE unset), transit
and grocery walk minutes are resolved via the Routes API and cached. For a
credentials-free fixture refresh, leave the Routes key empty or set
CASITA_ROUTES_OFFLINE=1.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from casita import place_context, storage  # noqa: E402


FIXTURES = [
    ROOT / "fixtures" / "demo.sqlite",
    ROOT / "src" / "casita" / "fixtures" / "demo.sqlite",
]


def backfill(path: Path) -> int:
    os.environ["CASITA_DB_PATH"] = str(path)
    # Force storage to reopen against this path.
    storage.DB_PATH = path  # type: ignore[attr-defined]
    n = 0
    with storage.connect() as conn:
        listings = storage.active_listings(conn)
        # Also enrich inactive so the fixture is complete if reactivated.
        rows = conn.execute("SELECT * FROM listings").fetchall()
        from casita.storage import _row_to_listing

        all_listings = [_row_to_listing(r) for r in rows]
        place_context.enrich_listings(all_listings)
        for L in all_listings:
            if L.lat is None:
                continue
            conn.execute(
                "UPDATE listings SET transit_walk_min=?, nearest_transit_kind=?, "
                "nearest_transit_name=?, nearest_rail_m=?, grocery_walk_min=?, "
                "nearest_grocery_name=?, fire_hazard=?, earthquake_hazard=?, "
                "flood_hazard=?, school_rating=?, school_label=?, school_walk_min=? WHERE key=?",
                (
                    L.transit_walk_min, L.nearest_transit_kind, L.nearest_transit_name,
                    L.nearest_rail_m, L.grocery_walk_min, L.nearest_grocery_name,
                    L.fire_hazard, L.earthquake_hazard, L.flood_hazard,
                    L.school_rating, L.school_label, L.school_walk_min, L.key,
                ),
            )
            n += 1
    return n


def main() -> None:
    primary = FIXTURES[0]
    count = backfill(primary)
    print(f"backfilled {count} rows → {primary}")
    for other in FIXTURES[1:]:
        shutil.copy2(primary, other)
        print(f"copied → {other}")


if __name__ == "__main__":
    main()
