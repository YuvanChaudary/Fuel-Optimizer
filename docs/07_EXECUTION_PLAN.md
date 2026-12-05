# 07 — Three-Day Execution Plan

## Day 1: data and route geometry

1. **Milestone 1 (complete, approved):**
   - Implement `scripts/preprocess_stations.py` with source audit, Canadian exclusion, identity conflict quarantine, deterministic deduplication, CONUS bounding-box coordinate validation, optional `--enrichment data/station_coordinates_verified.csv` join, and strict count reconciliation.
   - Run preprocessing on `data/fuel-prices-for-be-assessment.csv` (without fabricated coordinates: 0 accepted coordinate rows, 6,626 unresolved stations with reason `missing_enrichment`, and reconciled `data/data_quality_report.json`).
   - Implement and pass `tests/test_preprocessing.py` covering synthetic audit, normalization, conflict, price/name selection, enrichment fallback/validation, CONUS bounds, reconciliation, and determinism checks.
2. **Milestone 2 — Geospatial engine (complete, approved):**
   - Pin geospatial dependencies in `requirements.txt` (`pyproj==3.8.0`, `shapely==2.2.0`) for Python 3.15.2.
   - Implement `apps/geospatial/` (`config.py`, `exceptions.py`, `crs.py`, `spatial_index.py`, `route_geometry.py`, `corridor.py`, `detour_estimator.py`, `services.py`) providing CONUS-only WGS84 <-> EPSG:5070 projection with `always_xy=True`, thread-safe lazy `STRtree` spatial indexing with dataset fingerprinting and 0-station dataset handling, route linear referencing, 3.0-mile corridor filtering, detour estimation with verified-override support, and the effective leg-distance calculation contract.
   - Implement and pass geospatial unit test suites (`tests/test_crs.py`, `tests/test_spatial_index.py`, `tests/test_corridor.py`, `tests/test_route_geometry.py`, `tests/test_detour_estimator.py`) alongside `tests/test_preprocessing.py` via `python -m unittest discover -s tests -v`.
3. **Milestone 3 — Fuel optimization engine & brute-force verification (complete, approved):**
   - Implement Django-independent domain models and exceptions (`apps/routing/domain/models.py`, `apps/routing/domain/exceptions.py`), shared cost/reconciliation calculator (`apps/routing/services/cost_calculator.py`), and deterministic greedy optimizer (`apps/routing/services/fuel_optimizer.py`) with `EPSILON = 1e-9` boundary handling, Rule 3 target-selection priority, zero-purchase waypoint separation, and loop prevention.
   - Implement and pass `tests/test_optimizer.py` (validation, boundaries, rules, accounting, equal route-position rejection, coordinate/waypoint hardening) and `tests/test_optimizer_bruteforce.py` (independent event-quantity exhaustive reference solver over small synthetic station graphs).
4. **Milestone 4 — Django REST API implementation (complete, approved):**
   - Pin `Django==6.1.4` and `djangorestframework==3.18.2` in `requirements.txt` and configure `config/` (`settings.py`, `urls.py`, `wsgi.py`, `asgi.py`, `manage.py`) with `LocMemCache`, `1 MiB` request-size limits, and `AnonRateThrottle`.
   - Implement `POST /api/v1/optimize/` via `apps/api/` (`serializers.py`, `views.py`, `urls.py`, `exceptions.py`) and orchestration services (`apps/routing/services/routing_provider.py`, `cache_service.py`, `optimize_service.py`) connecting Milestone 2 geospatial and Milestone 3 optimizer layers with canonical response keys and error mapping.
   - Implement and pass `tests/test_api.py` covering mocked OpenRouteService directions (`1` vs `0` calls), full-precision & URL-normalized cache keys, CONUS pre-provider `422`, empty production dataset `200`/`422` outcomes, synthetic corridor integration, rate limits, and canonical schema locking.
5. **Milestone 5 — Frontend map visualization (complete, pending review):**
   - Enable `django.contrib.staticfiles`, `DjangoTemplates`, `STATIC_URL`, and `STATICFILES_DIRS` in `config/settings.py`; mount `DashboardView` at `GET /` (`apps/api/frontend_views.py`, `config/urls.py`).
   - Implement light professional responsive dashboard (`templates/index.html`, `static/css/styles.css`, `static/js/api.js`, `static/js/map.js`, `static/js/app.js`) with pinned Leaflet `1.9.4` SRI hashes, OpenStreetMap attribution, safe DOM rendering, empty-dataset warnings, and `400`/`422`/`429`/`500`/`502`/`504` error handling.
   - Implement and pass `tests/test_frontend.py` against a live Django WSGI + StaticFiles server.
6. **Final submission & Git/CI/CD phase (after Milestone 5 approval):**
   - Initialize Git, connect remote, add CI/CD workflow, README/Docker/`.env.example`/Postman deliverables, and populate `data/station_coordinates_verified.csv` when verified coordinates are supplied.

**Day 1 exit criteria:** deterministic preprocessing and `tests/test_preprocessing.py` passing; coordinate provenance and missing-coordinate fallback visible; CONUS boundary validation active; one mocked or controlled route response can produce ordered route-corridor candidates once verified coordinates are supplied.

## Day 2: optimizer and API

1. ~~Implement the transition model with separate `access_miles` and `egress_miles`.~~ (Done in Milestones 2–3)
2. ~~Implement the greedy decision process as a pure domain service.~~ (Done in Milestone 3)
3. ~~Add numerical, boundary, and infeasibility tests.~~ (Done in Milestone 3)
4. ~~Implement the **mandatory** brute-force verification suite in `tests/test_optimizer_bruteforce.py` comparing greedy cost and feasibility against an exhaustive solver on small synthetic graphs.~~ (Done in Milestone 3)
5. ~~Add the Django endpoint and serializers matching the locked response field names in [API contract](05_API_CONTRACT.md).~~ (Done in Milestone 4)
6. ~~Add caching and verify cold/hit provider-call counts (`1` vs `0`).~~ (Done in Milestone 4)
7. ~~Add consistent error handling (including pre-provider HTTP 422 for non-CONUS inputs and empty-dataset `NO_FEASIBLE_FUEL_PLAN` 422).~~ (Done in Milestone 4)

**Day 2 exit criteria:** optimizer unit tests and mandatory brute-force verification pass; API returns the locked JSON and GeoJSON schema; cache behavior and non-CONUS 422 rejection are demonstrated.

## Day 3: map and submission quality

1. ~~Build the Leaflet map from the locked `geojson` / `route` / `fuel_stops` API response fields.~~ (Done in Milestone 5)
2. ~~Add clear station markers, route, start, and finish.~~ (Done in Milestone 5)
3. Add README setup instructions, `.env.example`, and clear documentation of the CONUS-only geographic limitation.
4. Add Docker support if it can be completed without risking core correctness.
5. Prepare a Postman collection with representative success and error cases (including CONUS validation 422).
6. Measure actual cold and cached latency; report measurements honestly.
7. Record a concise Loom walkthrough under five minutes.
8. Verify the GitHub repository is reproducible from a clean checkout.

## Priority rule

If time becomes tight, preserve data correctness, physical feasibility, deterministic optimization with mandatory brute-force verification, CONUS validation, and the locked API contract before polishing the map or adding optional infrastructure.
