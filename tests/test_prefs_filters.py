from casita import filters, geo_join, place_context, prefs
from casita.models import Listing
from casita.prefs import Prefs


def _listing(**kwargs) -> Listing:
    base = dict(
        source="zillow",
        source_id="1",
        url="https://example.test/1",
        price=4000,
        dog_policy="dogs_ok",
        lat=37.78,
        lng=-122.46,
        transit_walk_min=8,
        nearest_transit_kind="bart",
        nearest_rail_m=300,
        grocery_walk_min=10,
        fire_hazard="none",
        earthquake_hazard="lower",
        school_rating=8.0,
    )
    base.update(kwargs)
    return Listing(**base)


def test_default_prefs_pass_everything_reasonable():
    p = prefs.load_prefs()
    assert p.name == "Casita classic"
    assert filters.passes_prefs(_listing(), p)
    assert not hasattr(p.risk, "flood") or "flood" not in p.model_dump()["risk"]


def test_price_range_and_sort():
    p = Prefs.model_validate({
        "price": {"min": 3500, "max": 4500, "sort": "asc"},
    })
    keep = _listing(price=4000, source_id="a")
    drop_low = _listing(price=3000, source_id="b")
    drop_high = _listing(price=5000, source_id="c")
    out = filters.apply_prefs([drop_high, keep, drop_low], p)
    assert [L.key for L in out] == ["zillow:a"]

    p2 = Prefs.model_validate({"price": {"sort": "desc"}})
    a = _listing(price=3000, source_id="1")
    b = _listing(price=5000, source_id="2")
    ordered = filters.apply_prefs([a, b], p2)
    assert [L.price for L in ordered] == [5000, 3000]


def test_transit_access_and_exposure():
    p = Prefs.model_validate({
        "transit": {
            "access": {"enabled": True, "max_walk_min": 10, "kinds": ["bart", "ferry"]},
            "exposure": {"enabled": True, "min_rail_m": 200},
        }
    })
    assert filters.passes_prefs(_listing(transit_walk_min=8, nearest_rail_m=250), p)
    assert not filters.passes_prefs(_listing(transit_walk_min=15), p)
    assert not filters.passes_prefs(_listing(nearest_rail_m=50), p)


def test_risk_exclude_and_school_min():
    p = Prefs.model_validate({
        "risk": {
            "fire": {"mode": "exclude", "max_ok": "moderate"},
            "earthquake": {"mode": "ignore", "max_ok": "higher"},
        },
        "schools": {"min_rating": 7},
    })
    assert filters.passes_prefs(_listing(), p)
    assert not filters.passes_prefs(_listing(fire_hazard="high"), p)
    assert not filters.passes_prefs(_listing(school_rating=5), p)


def test_beds_baths_and_drive_filters():
    p = Prefs.model_validate({
        "size": {"beds_min": 2, "baths_min": 1.5},
        "near": {"trail_max_drive_min": 20},
    })
    assert filters.passes_prefs(
        _listing(beds=2, baths=2),
        p,
        drive_minutes={"trail": 15},
    )
    assert not filters.passes_prefs(_listing(beds=1, baths=2), p, drive_minutes={"trail": 15})
    assert not filters.passes_prefs(_listing(beds=2, baths=1), p, drive_minutes={"trail": 15})
    assert not filters.passes_prefs(
        _listing(beds=2, baths=2),
        p,
        drive_minutes={"trail": 45},
    )


def test_context_enrich_inner_richmond(monkeypatch):
    monkeypatch.setenv("CASITA_ROUTES_OFFLINE", "1")
    L = Listing(
        source="manual",
        source_id="ir",
        url="https://example.test/ir",
        lat=37.7795,
        lng=-122.4660,
    )
    place_context.enrich_listing(L)
    assert L.transit_walk_min is not None
    assert L.grocery_walk_min is not None
    assert L.school_rating is not None
    assert L.school_walk_min is not None
    assert L.school_label is not None
    assert L.fire_hazard is not None
    assert L.earthquake_hazard is not None
    assert L.flood_hazard is None


def test_point_in_polygon_fire_file_loads():
    feats = geo_join.load_geojson(place_context.DATA_DIR / "fire_zones.geojson")
    assert isinstance(feats, list)
    assert len(feats) >= 1
