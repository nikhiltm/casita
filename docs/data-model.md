---
icon: lucide/database
---

# Data Model

SQLite is the system of record for the demo and local runs. The schema lives in
`src/casita/storage.py`.

Key tables:

| Table | Purpose |
| --- | --- |
| `listings` | One row per `(source, source_id)` listing, with normalized facts and enrichment |
| `runs` | Search run history |
| `listing_status` | Funnel status such as contacted, viewing scheduled, passed on |
| `votes` | Up/down preference signal with reviewer reason |
| `actions` | Append-only log for reversible local actions |
| `llm_facts` | Cached structured fact extraction |
| `llm_photo_reviews` | Cached Gemini photo review |
| `walk_cache` | Cached walking/driving minutes by rounded coordinates |

Location-context columns on `listings` (filled by `place_context.py` from
committed `data/` extracts):

| Column | Purpose |
| --- | --- |
| `transit_walk_min`, `nearest_transit_*`, `nearest_rail_m` | Transit access + rail-distance proxy |
| `grocery_walk_min`, `nearest_grocery_name` | Nearest grocery walk |
| `fire_hazard`, `earthquake_hazard` | CalFIRE / liquefaction-zone joins |
| `flood_hazard` | Unused (flood risk omitted); column kept for DB compatibility |
| `school_rating`, `school_label`, `school_walk_min` | Nearest-school Casita/CDE score + walk minutes |

Preference profiles live in `src/casita/prefs/*.json` and are applied by
`filters.py` (server render) and the index-page filter UI (client).

The committed demo fixture is `fixtures/demo.sqlite`. It keeps enriched listing
facts, photo reviews, cached route rows, and location-context columns. It
removes private conversations, attachments, pending URLs, contact fields, and
the chosen home.

## Ways This Could Go Further

The schema could be diagrammed, migrations could be formalized, or the fixture
build could become a checked script. Today, the schema is intentionally close
to the personal tool that produced it.
