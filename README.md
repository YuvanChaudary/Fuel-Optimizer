# Fuel Optimizer

A geospatial fuel-stop optimization platform that combines road-network routing, spatial corridor filtering, fuel-cost planning, and an interactive Leaflet map dashboard.

Built with **Django 6.1.4**, **Django REST Framework 3.18.2**, **Shapely 2.2.0**, **PyProj 3.8.0**, **OpenRouteService**, and **Leaflet 1.9.4**.

---

## 1. Problem Statement

Long-distance highway driving requires refuelling decisions that balance **station fuel prices**, **vehicle range constraints**, **remaining fuel**, and **off-route detour costs**:

- Fuel stations are distributed irregularly across geographic space rather than directly on the highway centerline.
- Choosing the cheapest station without accounting for detour miles, tank capacity, or remaining fuel can increase total spend or leave a vehicle stranded.
- External routing APIs are rate-limited and relatively slow, so an API must minimize upstream routing calls while remaining deterministic and fast.

---

## 2. Solution Overview

```text
User Input (Start / Finish WGS84 + Vehicle + Corridor)
    |
    v
Django REST API (POST /api/v1/optimize/)
    |
    v
Input Validation (WGS84, CONUS bounds, vehicle & corridor checks)
    |
    v
SHA-256 Cache Lookup (0 ORS calls on hit)
    |
    v
OpenRouteService Directions v2 GeoJSON (1 call on cache miss)
    |
    v
Route Geometry Processing (EPSG:4326 -> EPSG:5070 Conus Albers)
    |
    v
Spatial Station Filtering (Shapely STRtree + exact corridor distance)
    |
    v
Detour Estimation (Symmetric perpendicular offset approximation)
    |
    v
Fuel Optimization Engine (Greedy next-cheaper-station planner)
    |
    v
Fuel Accounting + GeoJSON FeatureCollection Response
    |
    v
Interactive Leaflet Dashboard (GET /)
```

---

## 3. Key Features

- **Single-call road routing** via the official HeiGIT OpenRouteService Directions v2 GeoJSON endpoint (`https://api.heigit.org/openrouteservice`).
- **Deterministic station preprocessing & deduplication** (`OPIS Truckstop ID` identity, minimum valid positive retail price selection, deterministic name selection, and conflict quarantine).
- **Traceable coordinate enrichment** with explicit provenance (`Geocode_Source`, `Geocode_Precision`, `Geocode_Confidence`, `Geocode_Notes`).
- **CRS transformations** between WGS84 (`EPSG:4326`) and NAD83 / Conus Albers (`EPSG:5070`) via PyProj.
- **Spatial indexing & corridor filtering** using a process-level lazily cached Shapely `STRtree` followed by exact projected geometry distance checks.
- **Geometric access/egress detour estimation** for candidate stations off the route centerline.
- **Fuel-cost optimization** honoring tank capacity, starting fuel, MPG, and forward-progress constraints.
- **Canonical fuel accounting** reconciling `starting_fuel + en_route_purchased - fuel_consumed = ending_fuel`.
- **SHA-256 response caching** with full-precision coordinate normalization, `-0.0` canonicalization, normalized provider URL identity, and dataset fingerprint invalidation (failed responses are never cached).
- **Interactive Leaflet 1.9.4 dashboard** with SRI-verified CDN assets, Stadia Maps Alidade Smooth basemap tiles, safe DOM rendering (`textContent`/`createElement`, no `innerHTML`), and responsive desktop/tablet/mobile layout.
- **Automated regression suite** (`95` unit and integration tests covering preprocessing, geospatial math, greedy vs. brute-force optimizer comparison, API contracts, caching, frontend security, and enrichment provenance).

---

## 4. Technology Stack

| Technology | Pinned Version | Purpose |
|---|---|---|
| **Python** | `3.12+` (tested locally on `3.15.2`) | Backend runtime |
| **Django** | `6.1.4` | Web framework, configuration, templating, static files, cache |
| **Django REST Framework** | `3.18.2` | REST API views, throttling, exception handling |
| **httpx** | `0.28.1` | Outbound HTTP client for OpenRouteService & geocoding scripts |
| **Shapely** | `2.2.0` | Route/station geometry operations and `STRtree` spatial index |
| **PyProj** | `3.8.0` | `EPSG:4326` ↔ `EPSG:5070` coordinate transformations |
| **python-dotenv** | `1.2.4` | Local `.env` loading |
| **OpenRouteService** | Directions v2 GeoJSON | Road-network route acquisition |
| **Leaflet** | `1.9.4` (SRI-pinned CDN) | Interactive map visualization |
| **Vanilla HTML5 / CSS3 / ES6 JS** | — | Lightweight frontend dashboard |
| **unittest** | Python stdlib | Automated regression & integration testing |

---

## 5. Architecture

```mermaid
flowchart LR
    UI["Leaflet Dashboard (GET /)"] --> API["DRF API View (POST /api/v1/optimize/)"]
    API --> SER["Request Serializer & CONUS Validation"]
    SER --> ORCH["OptimizeRouteService"]
    ORCH --> CACHE["OptimizationCacheService (LocMemCache + SHA-256)"]
    ORCH --> ORS["OpenRouteServiceClient (1 call on miss)"]
    ORCH --> GEO["GeospatialService (EPSG:5070 + Shapely STRtree)"]
    GEO --> DATA["Cleaned Station CSV (data/fuel_stations_clean.csv)"]
    ORCH --> OPT["Fuel Optimizer & Cost Calculator"]
    OPT --> RESP["Canonical JSON + GeoJSON FeatureCollection"]
    RESP --> UI
```

### Module Responsibilities

- `config/` — Django settings (`settings.py`), root URL routing (`urls.py`), WSGI/ASGI entrypoints.
- `apps/api/` — Request validation (`serializers.py`), API endpoint (`views.py`), dashboard template view (`frontend_views.py`), and safe error mapping (`exceptions.py`).
- `apps/geospatial/` — CRS projection (`crs.py`), route projection (`route_geometry.py`), `STRtree` spatial index (`spatial_index.py`), corridor filtering (`corridor.py`), detour estimation (`detour_estimator.py`), and facade (`services.py`).
- `apps/routing/domain/` — Immutable domain models (`VehicleConfig`, `FuelStation`, `FuelStop`, `PlanningWaypoint`, `FuelAccounting`, `OptimizationResult`) and domain exceptions.
- `apps/routing/services/` — ORS client (`routing_provider.py`), SHA-256 cache service (`cache_service.py`), greedy fuel optimizer (`fuel_optimizer.py`), fuel accounting (`cost_calculator.py`), and orchestration (`optimize_service.py`).
- `scripts/` — Auditable offline data preprocessing (`preprocess_stations.py`), address classification (`classify_station_addresses.py`), US Census batch geocoding (`geocode_census_batch.py`), and coordinate validation (`validate_census_coordinates.py`).
- `templates/` & `static/` — Light-theme dashboard (`index.html`, `styles.css`, `api.js`, `map.js`, `app.js`).
- `tests/` — Complete regression suite (`95` tests across 11 test modules).

---

## 6. Fuel Optimization Methodology

- **Default vehicle parameters:** `50.0 gal` tank capacity, `50.0 gal` starting fuel, `10.0 MPG` fuel economy (`500.0 mi` nominal range).
- **Greedy next-cheaper-station strategy:**
  1. From the current node (start or station), identify all strictly forward reachable stations within tank range (accounting for access/egress detours).
  2. If a cheaper station is reachable, purchase only the minimum fuel required to reach the first cheaper station (or `0` gallons if current fuel already suffices).
  3. Otherwise, if the destination is reachable on current tank capacity, buy only enough fuel to reach the destination; if not, fill to tank capacity and advance to the cheapest reachable forward station.
  4. If neither the destination nor any forward station is reachable, raise `NoFeasibleFuelPlan` (`HTTP 422`).
- **Fuel accounting:**
  - `starting_fuel_gallons + en_route_gallons_purchased - fuel_consumed_gallons = ending_fuel_gallons` (verified within `EPSILON = 1e-9`).
  - `initial_tank_cost_included` is always `false` — initial fuel already in the tank is excluded from `en_route_purchase_cost`.
- **Optimality disclosure:** The greedy heuristic is deterministic and physically feasible under the modeled constraints, but it is **not guaranteed globally optimal** across arbitrary detour/price tradeoffs. A documented brute-force reference solver in `tests/test_optimizer_bruteforce.py` explicitly verifies feasibility and documents a case where the greedy strategy has a higher cost than the exhaustive optimum.

---

## 7. Geospatial Processing

- **Coordinate systems:** API inputs and GeoJSON outputs use **WGS84 (`EPSG:4326`)** with GeoJSON `[longitude, latitude]` coordinate order. Internal CONUS spatial indexing, route projection, corridor distance, and station milepost calculations use **NAD83 / Conus Albers (`EPSG:5070`)**.
- **Two-stage corridor search:** Candidate stations are retrieved via bounding-box intersection on a cached Shapely `STRtree`, then filtered by exact projected perpendicular distance (`<= corridor_miles`).
- **Detour estimation:** Off-route station `access_miles` and `egress_miles` default to symmetric perpendicular offset approximations in `EPSG:5070` unless verified road-network overrides are supplied.
- **Road distance vs. projected polyline length:** `route.distance_miles` reports the ORS road-network `summary.distance`, whereas internal optimizer station projections use the `EPSG:5070` projected polyline length (`corridor_result.route.length_miles`). Because Conus Albers is an equal-area (not equidistant) projection, projected length differs slightly (`~0.004%–0.43%` across tested CONUS routes) from ORS road distance.

---

## 8. API Documentation

### Endpoint

```http
POST /api/v1/optimize/
Content-Type: application/json
```

### Example Request

```json
{
  "start": { "lat": 38.6270, "lng": -90.1994 },
  "finish": { "lat": 39.7339, "lng": -90.2290 },
  "vehicle": {
    "mpg": 10.0,
    "tank_capacity_gallons": 50.0,
    "starting_fuel_gallons": 6.0
  },
  "options": {
    "corridor_miles": 3.0
  }
}
```

### Example Successful Response (`HTTP 200`, Abbreviated Geometry)

```json
{
  "route": {
    "distance_miles": 92.2798,
    "duration_seconds": 6797.4,
    "geometry": {
      "type": "LineString",
      "coordinates": [[-90.1994, 38.6270], ["..."], [-90.2290, 39.7339]]
    }
  },
  "fuel_stops": [
    {
      "station_id": "71774",
      "name": "CASEYS #4292",
      "address": "1020 5TH ST",
      "city": "Carrollton",
      "state": "IL",
      "lat": 39.290722,
      "lng": -90.407006,
      "route_miles": 56.4365,
      "access_miles": 0.0043,
      "egress_miles": 0.0043,
      "retail_price_per_gallon": 3.239,
      "fuel_before_purchase_gallons": 0.3559,
      "purchase_gallons": 3.2684,
      "purchase_cost": 10.59,
      "fuel_after_purchase_gallons": 3.6243,
      "geocode_source": "US_Census_Bureau_Batch_Geocoder",
      "detour_estimate_method": "symmetric_perpendicular_offset_approximation"
    }
  ],
  "waypoints": [
    { "node_type": "start", "route_miles": 0.0, "fuel_before_purchase_gallons": 6.0, "purchase_gallons": 0.0 },
    { "node_type": "station", "station_id": "71774", "is_fuel_stop": true, "route_miles": 56.4365, "purchase_gallons": 3.2684 },
    { "node_type": "finish", "route_miles": 92.6749, "fuel_before_purchase_gallons": 0.0, "purchase_gallons": 0.0 }
  ],
  "fuel_accounting": {
    "starting_fuel_gallons": 6.0,
    "fuel_consumed_gallons": 9.2684,
    "en_route_gallons_purchased": 3.2684,
    "en_route_purchase_cost": 10.59,
    "ending_fuel_gallons": 0.0,
    "initial_tank_cost_included": false
  },
  "geojson": { "type": "FeatureCollection", "features": ["route", "start", "finish", "fuel_stop"] },
  "data_quality": {
    "verified_station_count": 3,
    "candidate_station_count": 1,
    "station_dataset_version": "2026-12-clean-unverified-0",
    "warnings": [
      "Fuel prices do not include live timestamps or verified fuel grades, and access/egress detours are geometric approximations."
    ]
  },
  "performance": {
    "cache_hit": false,
    "routing_api_calls": 1,
    "processing_time_ms": 1450.0
  }
}
```

### Error Responses & Caching

- `400` (`INVALID_REQUEST`): Missing/malformed fields, unknown keys, invalid WGS84 bounds, or identical start/finish (0 ORS calls).
- `422` (`UNSUPPORTED_REGION` / `NO_FEASIBLE_FUEL_PLAN`): Non-CONUS endpoints (0 ORS calls) or infeasible fuel plan.
- `429` (`RATE_LIMIT_EXCEEDED`): DRF `AnonRateThrottle` or upstream provider throttle.
- `500` (`ROUTING_CONFIGURATION_ERROR` / `INTERNAL_SERVER_ERROR`): Missing `ORS_API_KEY` or unexpected server error (no stack traces or secrets exposed).
- `502` / `504` (`ROUTING_PROVIDER_ERROR` / `ROUTING_PROVIDER_TIMEOUT`): Upstream routing failures.
- **Caching:** Successful `200` responses are cached in Django's `LocMemCache` under a SHA-256 key; repeated identical requests return `cache_hit: true` and `routing_api_calls: 0`. Failed responses (`400`, `422`, `429`, `500`, `502`, `504`) are never cached.

---

## 9. Frontend Dashboard

Served at `GET /` (`templates/index.html`, `static/css/styles.css`, `static/js/{api,map,app}.js`):

- Inputs for start/finish WGS84 coordinates, MPG, tank capacity, starting fuel, and corridor width, plus quick-fill route presets.
- Client-side validation, loading indicator, and duplicate-submission lock (`isSubmitting`).
- Leaflet `1.9.4` map (pinned SHA-384 SRI hashes) over Stadia Maps Alidade Smooth tiles (`Referrer-Policy: strict-origin-when-cross-origin`), displaying the GeoJSON `[lng, lat]` route polyline, start/destination markers, amber paid fuel-stop markers, distinct muted-slate zero-purchase waypoint markers, safe `textContent` popups, and non-blocking tile error notices.
- Responsive two-column desktop grid collapsing cleanly below `960px` with the map stacked above the sidebar.

---

## 10. Dataset Quality and Limitations

| Metric | Current Value |
|---|---:|
| Original OPIS CSV rows | `8,151` |
| Deduplicated US stations | `6,626` |
| Address-interpolated coordinates (`US_Census_Bureau_Batch_Geocoder`) | **`3`** (`OPIS 67682`, `70549`, `71774`) |
| Station-specific verified coordinates | **`0`** |
| Secondary enrichment accepted (Phase B4) | **`0`** |
| Unresolved stations | **`6,623`** |
| Coordinate coverage | **`0.0453%`** |

- The original OPIS fuel-prices CSV contains **no latitude/longitude columns**; `99.94%` of US records use highway-exit or route shorthand (e.g., `I-35, EXIT 271`, `US-13 & US-40`).
- Only the `3` US Census Bureau Batch Geocoder `Exact` street-address matches are included in `data/fuel_stations_clean.csv`, explicitly marked `Geocode_Precision=address_interpolated` with empty `Geocode_Confidence`. They are **street-segment interpolations, not verified fuel-pump entrances**.
- **Dataset redistribution hygiene:** Because redistribution rights for the original 8,151-row OPIS assessment CSV are not established, `data/fuel-prices-for-be-assessment.csv`, `data/unresolved_stations.csv`, and `data/geocoding_excluded.csv` are excluded from Git via `.gitignore`. To re-run full preprocessing locally, place your authorized copy of `fuel-prices-for-be-assessment.csv` in `data/` and run:
  ```powershell
  python scripts/preprocess_stations.py --input data/fuel-prices-for-be-assessment.csv --enrichment data/station_coordinates_verified.csv --output-dir data
  ```

---

## 11. Installation and Setup

```powershell
# 1. Create and activate a virtual environment
python -m venv .venv
.venv\Scripts\activate

# 2. Install pinned dependencies
pip install -r requirements.txt

# 3. Create your local environment file (never commit .env)
copy .env.example .env
```

Edit `.env` and set your own free OpenRouteService API key (`ORS_API_KEY=...` from [openrouteservice.org](https://openrouteservice.org/dev/#/signup)). The default endpoint is `https://api.heigit.org/openrouteservice`.

```powershell
# 4. Run Django system checks and start the local server
python manage.py check
python manage.py runserver 127.0.0.1:8000
```

Open `http://127.0.0.1:8000/` for the dashboard or send `POST` requests to `http://127.0.0.1:8000/api/v1/optimize/`.

---

## 12. Testing

```powershell
python manage.py check
python -m unittest discover -s tests -v
```

- **Current local suite:** `95` unit and integration tests (`0` failures, `0` errors; tests use mocked `httpx.MockTransport` responses and require no live ORS API key).
- **Coverage areas:** CSV preprocessing & deduplication (`test_preprocessing.py`), CRS transforms (`test_crs.py`), route projection (`test_route_geometry.py`), `STRtree` spatial indexing (`test_spatial_index.py`), corridor filtering (`test_corridor.py`), detour estimation (`test_detour_estimator.py`), greedy fuel optimizer (`test_optimizer.py`), brute-force reference comparison (`test_optimizer_bruteforce.py`), REST API validation/caching/error handling (`test_api.py`), frontend template/SRI/security/WSGI integration (`test_frontend.py`), and production enrichment provenance (`test_enrichment_b5.py`).

---

## 13. Documentation Index

| Document | Scope |
|---|---|
| [docs/README.md](docs/README.md) | Engineering documentation overview |
| [docs/00_SCOPE_AND_REQUIREMENTS.md](docs/00_SCOPE_AND_REQUIREMENTS.md) | Problem scope, constraints, and requirements |
| [docs/01_ARCHITECTURE.md](docs/01_ARCHITECTURE.md) | System architecture and layer boundaries |
| [docs/02_DATA_PREPROCESSING.md](docs/02_DATA_PREPROCESSING.md) | Station deduplication, price selection, and audit rules |
| [docs/03_ROUTING_AND_GEOSPATIAL.md](docs/03_ROUTING_AND_GEOSPATIAL.md) | `EPSG:5070` projection, `STRtree`, corridor & detour geometry |
| [docs/04_FUEL_OPTIMIZER.md](docs/04_FUEL_OPTIMIZER.md) | Greedy fuel-stop algorithm and fuel accounting invariants |
| [docs/05_API_CONTRACT.md](docs/05_API_CONTRACT.md) | Canonical `POST /api/v1/optimize/` request/response schema |
| [docs/05_API_DESIGN.md](docs/05_API_DESIGN.md) | API orchestration, caching, rate limiting, and error design |
| [docs/06_API_USAGE.md](docs/06_API_USAGE.md) | Environment variables, local usage, dashboard, and disclosures |
| [docs/06_TEST_PLAN.md](docs/06_TEST_PLAN.md) | Verification strategy across Milestones 1–6 |
| [docs/07_EXECUTION_PLAN.md](docs/07_EXECUTION_PLAN.md) | Milestone execution status |
| [docs/08_REVIEW_CHECKLIST.md](docs/08_REVIEW_CHECKLIST.md) | Engineering review checklist |

---

## 14. Known Limitations

1. **Very limited station coordinate coverage (`0.0453%`):** `6,623` of `6,626` US stations remain unresolved; routes requiring refuelling outside Carrollton IL, Beloit KS, or Denver City TX return `422 NO_FEASIBLE_FUEL_PLAN`.
2. **Address interpolation precision:** Accepted Census coordinates are street-segment interpolations, not verified station entrances.
3. **Geometric detour approximations:** Access/egress detours are straight-line offsets in `EPSG:5070`, not turn-by-turn road distances.
4. **Fuel price metadata:** Source prices lack live timestamps and verified fuel grades.
5. **Heuristic optimality:** The greedy optimizer can be suboptimal compared to an exhaustive solver on certain detour/price graphs.
6. **Process-local cache:** Default `LocMemCache` does not share state across multiple worker processes or survive restarts.
7. **External routing dependency:** Live routing requires a valid user-supplied `ORS_API_KEY` and HeiGIT OpenRouteService availability.

---

## 15. Future Improvements

- Expanded station-specific coordinate coverage using a licensed POI dataset or offline OSM `.osm.pbf` corridor matching under ODbL compliance.
- Road-network access/egress detour calculation rather than perpendicular geometric approximations.
- Dynamic-programming / global cost-optimization solver alongside the greedy heuristic.
- Shared distributed cache (e.g., Redis) for multi-worker deployments.
- Live fuel-price ingestion with timestamps and fuel-grade selection (diesel vs. unleaded).
- Automated headless browser E2E testing in CI.
