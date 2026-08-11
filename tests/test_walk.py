import sqlite3

from casita import walk


def test_routes_api_disabled_without_key(monkeypatch):
    monkeypatch.delenv("GOOGLE_MAPS_ROUTES_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    monkeypatch.delenv("CASITA_ROUTES_OFFLINE", raising=False)

    assert walk._routes_api_enabled() is False


def test_routes_api_disabled_when_offline(monkeypatch):
    monkeypatch.setenv("GOOGLE_MAPS_ROUTES_API_KEY", "fake-routes-key")
    monkeypatch.setenv("CASITA_ROUTES_OFFLINE", "1")

    assert walk._routes_api_enabled() is False


def test_routes_api_enabled_with_routes_key(monkeypatch):
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_MAPS_ROUTES_API_KEY", "fake-routes-key")
    monkeypatch.delenv("CASITA_ROUTES_OFFLINE", raising=False)

    assert walk._routes_api_enabled() is True
    assert walk.routes_api_key() == "fake-routes-key"


def test_routes_api_falls_back_to_legacy_key(monkeypatch):
    monkeypatch.delenv("GOOGLE_MAPS_ROUTES_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "fake-legacy-key")
    monkeypatch.delenv("CASITA_ROUTES_OFFLINE", raising=False)

    assert walk._routes_api_enabled() is True
    assert walk.routes_api_key() == "fake-legacy-key"


def test_places_api_key_prefers_places_over_legacy(monkeypatch):
    monkeypatch.setenv("GOOGLE_MAPS_PLACES_API_KEY", "places")
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "legacy")
    assert walk.places_api_key() == "places"


def test_cache_db_path_ignores_empty_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CASITA_ROUTE_CACHE_DB", "")
    assert walk._cache_db_path() == walk._DEFAULT_CACHE_DB
    monkeypatch.setenv("CASITA_ROUTE_CACHE_DB", str(tmp_path / "custom.sqlite"))
    assert walk._cache_db_path() == tmp_path / "custom.sqlite"


def test_ensure_walk_minutes_offline_haversine_no_cache_write(monkeypatch, tmp_path):
    monkeypatch.setenv("CASITA_ROUTES_OFFLINE", "1")
    monkeypatch.setenv("CASITA_ROUTE_CACHE_DB", str(tmp_path / "routes.sqlite"))
    monkeypatch.delenv("GOOGLE_MAPS_ROUTES_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)

    # Reset walk's cache connection so it picks up the temp DB path.
    walk._cache_connection = None
    walk._cache_connection_path = None

    pairs = [(37.78, -122.45, 37.79, -122.44)]
    out = walk.ensure_walk_minutes(pairs, mode="walk")
    key = (walk._rnd(37.78), walk._rnd(-122.45), walk._rnd(37.79), walk._rnd(-122.44))
    assert key in out
    assert out[key] >= 1
    assert walk._cache_get(37.78, -122.45, 37.79, -122.44) is None


def test_ensure_cache_migrates_mode_into_primary_key(tmp_path):
    db_path = tmp_path / "routes.sqlite"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """CREATE TABLE walk_cache (
                from_lat REAL, from_lng REAL,
                to_lat REAL, to_lng REAL,
                mode TEXT NOT NULL DEFAULT 'walk',
                minutes INTEGER NOT NULL,
                source TEXT NOT NULL,
                ts TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (from_lat, from_lng, to_lat, to_lng)
            )"""
        )
        conn.execute(
            "INSERT INTO walk_cache "
            "(from_lat, from_lng, to_lat, to_lng, mode, minutes, source) "
            "VALUES (1, 2, 3, 4, 'walk', 10, 'api')"
        )
        walk._ensure_cache(conn)

        pk_cols = {row[1] for row in conn.execute("PRAGMA table_info(walk_cache)") if row[5]}
        assert "mode" in pk_cols

        conn.execute(
            "INSERT INTO walk_cache "
            "(from_lat, from_lng, to_lat, to_lng, mode, minutes, source) "
            "VALUES (1, 2, 3, 4, 'drive', 5, 'api')"
        )
        count = conn.execute(
            "SELECT COUNT(*) FROM walk_cache WHERE from_lat=1 AND from_lng=2"
        ).fetchone()[0]
        assert count == 2
