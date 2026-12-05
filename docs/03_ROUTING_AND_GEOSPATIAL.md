# 03 — Routing and Geospatial Processing

## Routing-provider client

Use one directions request per cache miss to obtain route geometry, distance, and duration. Keep provider base URL, API key, profile, timeout, and retry policy in configuration/environment variables. Verify current official endpoint documentation, authentication, free-tier quotas, and terms before implementation.

Do not use a public demo routing server as a production fallback. Do not call a road-routing endpoint once per candidate station.

## Input formats

Support coordinate objects as the **primary API contract**:

```json
{
  "start": {"lat": 37.7749, "lng": -122.4194},
  "finish": {"lat": 34.0522, "lng": -118.2437}
}
```

If coordinate arrays are accepted, define them explicitly as GeoJSON order `[longitude, latitude]`. Never infer coordinate order.

If city-name inputs are supported:

- Resolve them **exclusively** using a bundled, versioned local US cities dataset.
- **Do not** call an external geocoding API for city-name resolution.
- Normalize city and state names before lookup (trim whitespace, normalize case, strip redundant punctuation, and normalize US state names/codes).
- Handle ambiguous city names explicitly: require a state code when a city name is not unique in the local dataset (reject ambiguous inputs with HTTP 400).
- Document clearly that resolved city coordinates are approximate city reference points, not exact street addresses.
- Maintain the routing call budget: the routing provider still receives **one directions request** on a cold cache miss, and identical cache hits make **zero** routing-provider calls.
- Keep endpoint city-name resolution strictly separate from fuel-station coordinates. Never achieve the one-routing-call target by silently substituting inaccurate city-centroid coordinates for actual fuel-station coordinates.

## Coordinate systems and geographic bounds

- API/GeoJSON coordinates: WGS84 / EPSG:4326 in `[longitude, latitude]` order.
- Contiguous-US spatial calculations: project both route and station points into **EPSG:5070** meters.
- Use `Transformer.from_crs(..., always_xy=True)`.
- Do not buffer or compare raw longitude/latitude degrees as though they were meters.
- Preserve original WGS84 coordinates for output.

For the three-day assessment implementation:

- Support the **contiguous United States (CONUS) only**.
- **Reject** Alaska, Hawaii, US territories, and any non-CONUS coordinates in this version.
- Validate both start and finish coordinates (after any local city-name resolution) against CONUS bounds **before** calling the routing provider.
- Return **HTTP 422** for unsupported geographic regions.
- Do **not** silently project unsupported coordinates into EPSG:5070.
- Do **not** expand the implementation into a region-aware multi-projection system; that is outside the current assessment scope.

## Candidate search and route projection

1. Decode the route LineString.
2. Build a projected route geometry.
3. Query the prebuilt STRtree with a configurable corridor buffer (initial default can be 3 miles; widen only if justified).
4. Project candidate stations onto the route.
5. Compute along-route distance and perpendicular offset.
6. Sort candidates by along-route distance and apply deterministic tie-breaking.
7. Deduplicate candidate representations by stable station ID.

The corridor is a candidate-discovery mechanism, not proof that a station is accessible from the route.

## Access and egress estimates

Store `access_miles` and `egress_miles` separately. Record how each estimate was produced and its confidence. If using a symmetric geometric approximation, label it as an approximation. Do not present it as a verified road-network detour.

For a transition from node `u` to node `v`:

```text
effective_leg_miles =
    (v.route_miles - u.route_miles)
    + u.egress_miles
    + v.access_miles
```

The start and finish have zero access/egress unless the input model explicitly says otherwise. A station waypoint includes its access and egress even when no fuel is purchased there.

## Milestone 2 implementation details (`apps/geospatial/`)

The reusable CONUS geospatial engine is implemented in `apps/geospatial/` with `pyproj==3.8.0` and `shapely==2.2.0` (pinned in `requirements.txt`):

- **`config.py` & `exceptions.py`**: Define `WGS84_CRS = "EPSG:4326"`, `CONUS_PROJECTED_CRS = "EPSG:5070"`, `METERS_PER_MILE = 1609.344`, CONUS rectangular bounds (`lat` in `[24.396308, 49.384358]`, `lon` in `[-124.848974, -66.885444]`), default corridor width (`3.0` miles), default access/egress factors (`1.0` / `1.0`), `GeospatialConfig`, and domain exceptions (`GeospatialError`, `InvalidCoordinateError`, `UnsupportedRegionError`, `InvalidRouteGeometryError`, `InvalidDetourParameterError`, `InvalidLegTransitionError`, `StationDatasetError`).
- **`crs.py`**: Implements `validate_wgs84_coordinate`, `is_within_conus_bounds`, `validate_conus_coordinate`, `project_to_conus`, `project_from_conus`, `meters_to_miles`, and `miles_to_meters`. Cached `pyproj.Transformer.from_crs(..., always_xy=True)` instances enforce explicit `(longitude, latitude)` axis order (`OGC:CRS84` <-> `EPSG:5070`) and reject non-finite or out-of-CONUS coordinates before projection. CONUS bounds checking uses an approximate rectangular bounding box consistent with Milestone 1 rather than a state polygon.
- **`spatial_index.py`**: Loads cleaned station CSVs (`load_clean_stations_csv`), builds projected `EPSG:5070` `Point` geometries and a `shapely.STRtree` (`StationSpatialIndex`), and manages thread-safe lazy reuse plus automatic rebuilds via `SpatialIndexManager` (`threading.Lock` + `DatasetFingerprint` tracking path, `mtime_ns`, `size_bytes`, `dataset_version`, and CRS) and explicit invalidation (`invalidate_station_spatial_index()`). Empty 0-station datasets (such as the current un-enriched `data/fuel_stations_clean.csv`) return an empty index cleanly without raising errors.
- **`route_geometry.py`**: `validate_and_project_route` accepts coordinate sequences, coordinate dicts, or Shapely `LineString` inputs, validates every vertex against CONUS bounds, projects to `EPSG:5070`, and rejects empty, single-point, or zero-length routes. `project_station_onto_route` uses `LineString.project()` and `.interpolate()` for linear referencing; on looped or self-near routes, the nearest projected route point (`min` distance) is selected deterministically.
- **`corridor.py`**: `query_route_corridor` buffers the projected route by `corridor_meters`, performs coarse `STRtree` envelope filtering, then applies exact metric distance filtering (`perpendicular_distance_meters <= corridor_meters`), computes linear referencing and detour estimates, and sorts candidates deterministically by `(route_miles, perpendicular_distance_miles, station_id)`.
- **`detour_estimator.py` & `services.py`**: `estimate_station_detour` applies configurable symmetric/asymmetric perpendicular-offset factors (`symmetric_perpendicular_offset_approximation`) while preserving explicit `verified_access_miles` / `verified_egress_miles` overrides when provided (`explicit_verified_override` / `partial_verified_override`). `calculate_effective_leg_distance` implements the strict forward transition formula. `GeospatialService` exposes these operations cleanly for Milestone 3/4 callers.

### Verification and current dataset state

- Install geospatial dependencies with `pip install -r requirements.txt` and run the test suite with `python -m unittest discover -s tests -v`.
- With `data/station_coordinates_verified.csv` not yet populated, `data/fuel_stations_clean.csv` has 0 verified station rows, so `GeospatialService.find_corridor_candidates()` currently returns 0 candidates with an explicit non-failing status message (`No stations are currently indexed; returning empty corridor candidate list.`).
- Milestone 2 synthetic benchmark timings were measured using 6,626 uniformly distributed synthetic CONUS station points on a 993.68-mile multi-segment route (seed `42`, Python 3.15.2 / `pyproj 3.8.0` / `shapely 2.2.0`): index construction took `98.88 ms` and 3.0-mile corridor querying took `2.91 ms` (narrowing 570 bounding-box hits to 10 exact-corridor candidates). **These are not real station-coordinate measurements.** The benchmark results are preliminary and must be re-measured when verified production station coordinates become available in `data/station_coordinates_verified.csv`.

## Important limitation

A station near a route line may be on the wrong side of a divided highway, behind a barrier, or reachable only by a longer road detour. The assessment implementation should disclose this limitation rather than implying that geometric proximity establishes road accessibility.
