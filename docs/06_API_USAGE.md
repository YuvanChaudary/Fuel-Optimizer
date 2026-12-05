# 06 — API Usage, Configuration & Verification

## Environment Variables

Configure via process environment or a local `.env` file (never commit real API keys):

| Variable | Default | Purpose |
|---|---|---|
| `ORS_API_KEY` | `""` (required for live routing) | OpenRouteService API key sent in `Authorization` header |
| `ORS_BASE_URL` | `https://api.heigit.org/openrouteservice` | Official HeiGIT OpenRouteService API base URL (legacy `https://api.openrouteservice.org` was removed on 2026-11-24 and now returns `HTTP 410`) |
| `ORS_PROFILE` | `driving-car` | Routing profile (`driving-car`, `driving-hgv`, etc.) |
| `ORS_CONNECT_TIMEOUT_SECONDS` | `5.0` | HTTP connection timeout in seconds |
| `ORS_READ_TIMEOUT_SECONDS` | `15.0` | HTTP read/write timeout in seconds |
| `OPTIMIZER_CACHE_TTL_SECONDS` | `3600` | TTL (seconds) for cached successful optimization responses |
| `OPTIMIZER_CACHE_MAX_ENTRIES` | `1000` | Max entries for local-memory cache |
| `CLEAN_STATIONS_CSV_PATH` | `data/fuel_stations_clean.csv` | Path to cleaned verified station CSV |
| `STATION_DATASET_VERSION` | `2026-12-clean-unverified-0` | Explicit dataset version token included in cache keys |
| `RATE_LIMIT_ENABLED` | `True` | Enables DRF `AnonRateThrottle` |
| `API_RATE_THROTTLE_RATE` | `60/minute` | Request throttle threshold |
| `DATA_UPLOAD_MAX_MEMORY_SIZE` | `1048576` | Max request payload bytes (`1 MiB`) |
| `DJANGO_DEBUG` | `True` | Set `False` outside local development |
| `DJANGO_SECRET_KEY` | dev placeholder | Override with a strong random secret in non-dev environments |

## Running Checks & Tests

```powershell
# Django system check
python manage.py check

# Complete Milestone 1-4 regression suite (mocked routing provider; no live API calls)
python -m unittest discover -s tests -v

# Start local development server (serves both the dashboard at GET / and API at POST /api/v1/optimize/)
python manage.py runserver 127.0.0.1:8000
```

## Frontend Route Visualization Dashboard

1. Start the Django server with `python manage.py runserver 127.0.0.1:8000` (with `ORS_API_KEY` set for live routing).
2. Open `http://127.0.0.1:8000/` in a modern browser.
3. The dashboard (`templates/index.html`, `static/css/styles.css`, `static/js/api.js`, `static/js/map.js`, `static/js/app.js`) validates inputs client-side, prevents duplicate submissions, and calls `POST /api/v1/optimize/` on the same origin—never calling OpenRouteService directly or exposing `ORS_API_KEY`.
4. Map rendering uses Leaflet `1.9.4` (pinned with verified SHA-384 SRI hashes) with Stadia Maps Alidade Smooth tiles (`MAP_TILE_URL`, optional `STADIA_MAPS_API_KEY` for non-localhost deployments) and full Stadia Maps / OpenMapTiles / OpenStreetMap attribution, displaying the GeoJSON `[lng, lat]` route, start/destination markers, positive-purchase fuel stops, and zero-purchase planning waypoints.
5. Automated frontend asset, SRI, safe-DOM, and live WSGI integration checks run in `tests/test_frontend.py` using mocked routing responses.

## Example Request (Postman / HTTP)

*Illustrative Postman / HTTP example (not executed live against OpenRouteService unless `ORS_API_KEY` is supplied):*

- **Method & URL:** `POST http://127.0.0.1:8000/api/v1/optimize/`
- **Headers:** `Content-Type: application/json`
- **Body (raw JSON):**

```json
{
  "start": {
    "lat": 30.2672,
    "lng": -97.7431
  },
  "finish": {
    "lat": 32.7767,
    "lng": -96.7970
  },
  "vehicle": {
    "mpg": 10.0,
    "tank_capacity_gallons": 50.0,
    "starting_fuel_gallons": 50.0
  },
  "options": {
    "corridor_miles": 3.0
  }
}
```

## Disclosed Limitations

1. **Limited coordinate-enriched production coverage (`0.0453%`):** `data/fuel_stations_clean.csv` currently contains **`3` address-interpolated stations** (`OPIS 67682` Beloit KS, `OPIS 70549` Denver City TX, `OPIS 71774` Carrollton IL) derived from US Census Bureau Batch Geocoder street-segment interpolation (`Geocode_Precision=address_interpolated`, empty `Geocode_Confidence`), **`0` station-specific verified stations**, and **`6,623` unresolved stations** in `data/unresolved_stations.csv` (including `OPIS 72350` `no_match` and `0` secondary-enrichment matches accepted in Phase B4). Census address interpolation estimates placement along a street segment rather than a verified truck-stop parcel or entrance. Routes reachable on starting fuel succeed (`HTTP 200`); routes requiring refuelling outside those 3 locations return `HTTP 422` (`NO_FEASIBLE_FUEL_PLAN`).
2. **Geometric detour approximations:** Station `access_miles` and `egress_miles` are straight-line perpendicular approximations in `EPSG:5070` unless verified road-network overrides exist; corridor proximity does not prove divided-highway accessibility.
3. **Price metadata omissions:** The source dataset has no price timestamp or fuel-grade field; fuel prices must not be interpreted as real-time live pump prices or a verified grade.
4. **Heuristic optimality:** The greedy optimizer is deterministic and physically feasible under the stated model, but it is not a global optimality guarantee over arbitrary detour/price tradeoffs.
5. **Local-memory cache scope:** Default `LocMemCache` caches per process and is intended for local development/single-process runs.
