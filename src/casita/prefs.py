"""Declarative preference profiles for filtering and sorting listings.

Classic Casita assumptions live in prefs/default.json with new filters off so
the demo matches historical behavior until the UI (or CASITA_PREFS) changes them.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

PACKAGE_ROOT = Path(__file__).resolve().parent
PREFS_DIR = PACKAGE_ROOT / "prefs"
DEFAULT_PREFS_PATH = PREFS_DIR / "default.json"

DogMin = Literal["large_ok", "dogs_ok", "small_only"] | None
PriceSort = Literal["default", "asc", "desc"]
RiskMode = Literal["ignore", "warn", "exclude"]
FireLevel = Literal["none", "moderate", "high", "very_high"]
QuakeLevel = Literal["lower", "moderate", "higher"]
TransitKind = Literal["bart", "muni_rail", "caltrain", "ferry", "bus"]

DOG_RANK = {"no_dogs": 0, "small_only": 1, "dogs_ok": 2, "large_ok": 3}
FIRE_RANK = {"none": 0, "moderate": 1, "high": 2, "very_high": 3}
QUAKE_RANK = {"lower": 0, "moderate": 1, "higher": 2}


class PricePrefs(BaseModel):
    min: int | None = None
    max: int | None = None
    sort: PriceSort = "default"


class NearPrefs(BaseModel):
    trail_max_walk_min: int | None = None
    beach_max_walk_min: int | None = None
    bakery_max_walk_min: int | None = None
    grocery_max_walk_min: int | None = None
    trail_max_drive_min: int | None = None
    beach_max_drive_min: int | None = None
    bakery_max_drive_min: int | None = None


class SizePrefs(BaseModel):
    beds_min: float | None = None
    baths_min: float | None = None


class TransitAccessPrefs(BaseModel):
    enabled: bool = False
    max_walk_min: int | None = None
    kinds: list[str] = Field(default_factory=lambda: ["bart", "muni_rail", "ferry"])


class TransitExposurePrefs(BaseModel):
    enabled: bool = False
    min_rail_m: int | None = None


class TransitPrefs(BaseModel):
    access: TransitAccessPrefs = Field(default_factory=TransitAccessPrefs)
    exposure: TransitExposurePrefs = Field(default_factory=TransitExposurePrefs)


class RiskRule(BaseModel):
    mode: RiskMode = "ignore"
    max_ok: str = "very_high"


class RiskPrefs(BaseModel):
    fire: RiskRule = Field(default_factory=lambda: RiskRule(max_ok="very_high"))
    earthquake: RiskRule = Field(default_factory=lambda: RiskRule(max_ok="higher"))


class SchoolPrefs(BaseModel):
    min_rating: float | None = None


class Prefs(BaseModel):
    name: str = "Casita classic"
    dog_policy_min: DogMin = None
    price: PricePrefs = Field(default_factory=PricePrefs)
    size: SizePrefs = Field(default_factory=SizePrefs)
    near: NearPrefs = Field(default_factory=NearPrefs)
    transit: TransitPrefs = Field(default_factory=TransitPrefs)
    risk: RiskPrefs = Field(default_factory=RiskPrefs)
    schools: SchoolPrefs = Field(default_factory=SchoolPrefs)


def prefs_path() -> Path:
    override = os.environ.get("CASITA_PREFS")
    if override:
        return Path(override)
    return DEFAULT_PREFS_PATH


def load_prefs(path: Path | None = None) -> Prefs:
    p = path or prefs_path()
    data = json.loads(p.read_text())
    return Prefs.model_validate(data)


def list_presets() -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    if not PREFS_DIR.exists():
        return out
    for path in sorted(PREFS_DIR.glob("*.json")):
        try:
            name = json.loads(path.read_text()).get("name") or path.stem
        except Exception:
            name = path.stem
        out.append((name, path))
    return out


def criteria_brief(prefs: Prefs) -> str:
    """Compact text for LLM ranking prompts."""
    bits: list[str] = [f"Profile: {prefs.name}"]
    if prefs.dog_policy_min:
        bits.append(f"Dog policy at least: {prefs.dog_policy_min}")
    if prefs.price.min is not None or prefs.price.max is not None:
        bits.append(f"Price: {prefs.price.min or 0}–{prefs.price.max or '∞'}")
    if prefs.price.sort != "default":
        bits.append(f"Sort price {prefs.price.sort}")
    if prefs.size.beds_min is not None:
        bits.append(f"Beds ≥ {prefs.size.beds_min:g}")
    if prefs.size.baths_min is not None:
        bits.append(f"Baths ≥ {prefs.size.baths_min:g}")
    for label, val in [
        ("trail walk ≤", prefs.near.trail_max_walk_min),
        ("beach walk ≤", prefs.near.beach_max_walk_min),
        ("bakery walk ≤", prefs.near.bakery_max_walk_min),
        ("grocery walk ≤", prefs.near.grocery_max_walk_min),
        ("trail drive ≤", prefs.near.trail_max_drive_min),
        ("beach drive ≤", prefs.near.beach_max_drive_min),
        ("bakery drive ≤", prefs.near.bakery_max_drive_min),
    ]:
        if val is not None:
            bits.append(f"{label} {val} min")
    if prefs.transit.access.enabled and prefs.transit.access.max_walk_min is not None:
        kinds = ",".join(prefs.transit.access.kinds)
        bits.append(f"Transit access ≤ {prefs.transit.access.max_walk_min} min ({kinds})")
    if prefs.transit.exposure.enabled and prefs.transit.exposure.min_rail_m is not None:
        bits.append(f"Min distance from rail {prefs.transit.exposure.min_rail_m} m")
    for key, rule in [
        ("fire", prefs.risk.fire),
        ("earthquake", prefs.risk.earthquake),
    ]:
        if rule.mode != "ignore":
            bits.append(f"{key}: {rule.mode} above {rule.max_ok}")
    if prefs.schools.min_rating is not None:
        bits.append(f"School rating ≥ {prefs.schools.min_rating}")
    return "; ".join(bits)


def prefs_public_dict(prefs: Prefs) -> dict[str, Any]:
    return prefs.model_dump()
