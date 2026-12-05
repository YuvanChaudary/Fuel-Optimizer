# 08 — Engineering Review Checklist

## Data

- [ ] Original CSV remains unchanged.
- [ ] Canadian province codes are excluded.
- [ ] Deduplication key is `OPIS Truckstop ID`.
- [ ] Identity-field conflicts are detected.
- [ ] Price and name selection are deterministic.
- [ ] Coordinate source, precision, and confidence are retained.
- [ ] Unresolved stations are excluded from active route matching.
- [ ] No city centroid is represented as an actual station coordinate.

## Geospatial and input resolution

- [ ] Coordinate objects (`{"lat": ..., "lng": ...}`) are the primary input contract.
- [ ] If city-name inputs are supported, resolution uses only a bundled, versioned local US cities dataset with city/state normalization, explicit ambiguity rejection requiring a state code, and zero external geocoding API calls.
- [ ] City coordinates (if supported) are documented as approximate reference points and never substituted for fuel-station coordinates.
- [ ] Input and output coordinate order is explicit.
- [ ] Contiguous United States (CONUS) only is enforced; Alaska, Hawaii, US territories, and non-CONUS coordinates are rejected with HTTP 422 before calling the routing provider.
- [ ] Unsupported non-CONUS coordinates are never silently projected into EPSG:5070.
- [ ] Projected calculations use EPSG:5070 in meters (`always_xy=True`).
- [ ] Spatial index is built once per process, not per request.
- [ ] Corridor candidates are not assumed to be road-accessible.
- [ ] Access and egress estimates are labelled and traceable.
- [ ] Each transition accounts for current-node egress and target-node access exactly once.

## Fuel model and verification

- [ ] Start fuel is 50 gallons.
- [ ] MPG is 10.
- [ ] Tank capacity is 50 gallons.
- [ ] Reachability uses current fuel, not always full-tank range.
- [ ] Full-tank reachability never exceeds 500 theoretical miles before detours.
- [ ] Cheaper reachable nodes are treated as waypoints, not automatic purchase stops.
- [ ] Only positive purchases appear in `fuel_stops`; `waypoints` may include zero-purchase planning waypoints.
- [ ] Tank capacity and non-negative fuel are enforced.
- [ ] Destination is treated as a terminal node, not a purchasable station.
- [ ] Initial tank cost is excluded and disclosed (`initial_tank_cost_included: false`).
- [ ] En-route purchase cost is not mislabeled as total trip fuel cost.
- [ ] Mandatory brute-force test module (`apps/routing/tests/test_optimizer_bruteforce.py` or `tests/test_optimizer_bruteforce.py`) exists and passes against an exhaustive reference solver on small synthetic cases (prices, spacing, access/egress, tank capacity, reachability).
- [ ] Any discrepancy between greedy and exhaustive solvers is fixed or its exact differing assumptions are documented (never hidden by weakening tests).
- [ ] Small-case brute-force verification is clearly distinguished from a mathematical proof of optimality for all real-world routes.

## API and performance

- [ ] Response matches the locked top-level keys (`route`, `fuel_stops`, `waypoints`, `fuel_accounting`, `geojson`, `data_quality`, `performance`) and locked nested keys in [API contract](05_API_CONTRACT.md).
- [ ] `geojson` is a valid GeoJSON `FeatureCollection` containing the route, start, finish, and selected `fuel_stops`.
- [ ] One route request on a cold cache miss (`routing_api_calls: 1`).
- [ ] Zero route requests on a cache hit (`routing_api_calls: 0`).
- [ ] Cache key includes normalized inputs and data/algorithm versions.
- [ ] Provider URL and quota are verified from official documentation.
- [ ] Timeouts and upstream errors are handled.
- [ ] Latency claims are based on measurements (`processing_time_ms`).

## Submission

- [ ] README contains exact setup and run commands and clearly documents the CONUS-only limitation.
- [ ] `.env.example` contains placeholders, not secrets.
- [ ] Tests run from a clean checkout.
- [ ] Postman collection covers success and failure (including non-CONUS 422).
- [ ] Map reflects the same response returned by the API.
- [ ] Loom is no longer than five minutes.
- [ ] GitHub repository contains no API keys or private data.
