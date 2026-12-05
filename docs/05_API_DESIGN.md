# 05 — API Design & Milestone 4 Architecture

## Overview

Milestone 4 wires the approved Milestone 1 cleaned dataset schema, Milestone 2 CONUS geospatial engine (`apps/geospatial/`), and Milestone 3 domain/greedy optimizer (`apps/routing/domain/`, `apps/routing/services/`) into a modular Django + Django REST Framework API exposing `POST /api/v1/optimize/`.

## Module Responsibilities

| Module | Responsibility |
|---|---|
| `config/settings.py` | Django/DRF settings, `LocMemCache`, `DATA_UPLOAD_MAX_MEMORY_SIZE` (`1 MiB`), `AnonRateThrottle`, and environment-driven OpenRouteService configuration |
| `apps/api/serializers.py` | Strict request validation (`start`, `finish`, optional `vehicle` & `options`), unknown-key rejection, WGS84 validation (`400`), identical-endpoint rejection (`400`), and pre-provider CONUS enforcement (`422`) |
| `apps/api/views.py` | Thin DRF `APIView` (`OptimizeFuelRouteView`) accepting validated requests and returning canonical JSON |
| `apps/api/exceptions.py` | Custom DRF exception handler translating domain, geospatial, routing, throttle, and unexpected exceptions into safe HTTP status codes (`400`, `422`, `429`, `500`, `502`, `504`) without exposing secrets or stack traces |
| `apps/routing/services/routing_provider.py` | `OpenRouteServiceClient` executing at most one Directions v2 GeoJSON `POST` per uncached API request using configured connect/read timeouts, `Authorization` header auth, meter-to-mile conversion, and strict geometry validation (no public OSRM fallback) |
| `apps/routing/services/cache_service.py` | `OptimizationCacheService` & `build_optimization_cache_key` storing deep-copied successful responses with SHA-256 keys covering normalized endpoints, `VehicleConfig`, `corridor_miles`, `DatasetFingerprint`, `OPTIMIZER_ALGORITHM_VERSION`, and `ORS_PROFILE` |
| `apps/routing/services/optimize_service.py` | `OptimizeRouteService` reusing process-level lazy `StationSpatialIndex`, enforcing cache-hit `0`-call / miss `1`-call routing, filtering strictly interior forward corridor stations, invoking `optimize_fuel_plan()`, and assembling the canonical response + GeoJSON `FeatureCollection` |

## Empty Production Index & Geospatial Boundary Handling

1. **Lazy spatial index reuse:** `get_station_spatial_index()` loads `CLEAN_STATIONS_CSV_PATH` once per process under `threading.Lock` and rebuilds automatically only if file path, `mtime_ns`, `size_bytes`, version, or CRS changes.
2. **Endpoint-clamped corridor projections:** Corridor stations that project cleanly onto interior route mileposts `(EPSILON, route.length_miles - EPSILON)` are forwarded to `optimize_fuel_plan()`, while boundary-clamped candidates are disclosed in `data_quality.warnings`.
3. **Zero verified production coordinates:**
   - When the approved optimizer reaches destination on `starting_fuel_gallons`, HTTP `200` is returned with `fuel_stops: []`, accurate effective-distance accounting, `verified_station_count: 0`, and an explicit empty-dataset warning.
   - When refuelling is required, `NoFeasibleFuelPlan` maps to HTTP `422` (`NO_FEASIBLE_FUEL_PLAN`) explaining that `0` verified stations are indexed in the active production dataset.

## Cache Backend Limitations

Django is configured with `django.core.cache.backends.locmem.LocMemCache` (`MAX_ENTRIES = 1000` by default) for single-process development without requiring Redis. In multi-worker or multi-host production deployments, `LocMemCache` is per-process and not shared across workers; replace `CACHES["default"]` with a shared backend (such as Redis) when scaling horizontally.
