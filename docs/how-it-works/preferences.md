---
icon: lucide/sliders-horizontal
---

# Preferences & Filters

Classic Casita baked household taste into ranking code. Preferences are now a
declarative profile (`prefs.py` + JSON under `src/casita/prefs/`).

The default profile keeps new filters off so the demo still reads as the
original large-dog / trail / bakery search. The UI and `CASITA_PREFS` /
`casita demo --prefs` can tighten:

- Dog policy minimum
- Price min / max and price sort
- Max walk / drive to trail, beach, bakery; max walk to grocery
- Beds / baths minimums
- Transit access (max walk to BART / Muni rail / ferry) and rail exposure (min meters)
- Fire (CalFIRE FHSZ) and seismic / liquefaction severity caps
- Minimum school rating (Casita score from CDE Dashboard colors; nearest school, not attendance zones)

Flood risk is intentionally omitted.

## Data extracts

Committed files under `src/casita/data/` are built offline:

```bash
# Public sources (GTFS / OSM / CalFIRE) — no Google key
uv run python scripts/build_place_data.py

# School scores from California School Dashboard (no key)
uv run python scripts/build_schools_cde.py

# Optional: refresh groceries from Google Places (needs billing key)
# Enable Places API (New), then:
cp .env.example .env   # set GOOGLE_MAPS_PLACES_API_KEY=
uv run python scripts/build_place_data_google.py

# Live enrich also uses GOOGLE_MAPS_ROUTES_API_KEY for accurate walk/drive
# minutes (anchors + transit/grocery). Demo stays offline via
# CASITA_ROUTES_OFFLINE=1.

# Join onto the demo sqlite fixture
uv run python scripts/backfill_context.py
uv run casita demo
```

`place_context.py` joins those extracts onto listings during `enrich` and
demo render. The fixture ships pre-joined columns so `casita demo` stays
offline and reviewers need no API key.

## Refreshing the demo fixture with live listings

`casita demo` never scrapes. To replace `fixtures/demo.sqlite` with a fresh
sanitized snapshot of your local DB:

1. **Search** (headed browser; solve captchas when prompted):
   ```bash
   uv run casita solve          # optional: warm Zillow session
   uv run casita search --headed --local
   ```
2. **Enrich** (needs `CASITA_GCP_PROJECT` + Vertex for Gemini):
   ```bash
   uv run casita enrich --local
   ```
3. **Location context** (grocery/transit/schools/risk; Routes if enabled):
   ```bash
   # Point at your live local DB if it isn't the default casita.db
   # export CASITA_DB_PATH=/path/to/casita.db
   uv run python scripts/backfill_context.py   # only if you want the demo fixtures updated
   ```
   For the live DB itself, context is written during `enrich` / render. To
   bake context into the demo fixture after copying (step 5), run backfill.
4. **Preview live data** (not the fixture):
   ```bash
   uv run casita show --local
   ```
5. **Promote into the demo fixture** — copy your local SQLite, strip private
   fields (contacts, conversations, attachments, chosen home, API keys),
   ensure `walk_cache` route rows you need are present, then:
   ```bash
   cp /path/to/sanitized.sqlite fixtures/demo.sqlite
   cp fixtures/demo.sqlite src/casita/fixtures/demo.sqlite
   CASITA_ROUTES_OFFLINE=1 uv run python scripts/backfill_context.py
   uv run python scripts/validate_public.py
   uv run casita demo
   ```

Without Vertex / a successful search, keep using the committed fixture.
