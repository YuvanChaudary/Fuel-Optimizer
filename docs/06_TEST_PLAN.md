# 06 — Test Plan

## Dataset tests

- Canadian province rows are excluded.
- Expected US row and unique-ID counts match the audit.
- Duplicate OPIS IDs are collapsed deterministically.
- Identity fields are consistent within each ID or the record is flagged.
- Minimum valid retail price is selected.
- Longest-name tie-break uses `(len(name), name)`.
- Missing/invalid IDs, prices, and coordinates are reported.
- Unresolved stations are not indexed.

## Geospatial and input-resolution tests

- Coordinate-object inputs (`{"lat": ..., "lng": ...}`) are accepted as the primary input format.
- If city-name inputs are supported:
  - resolution uses only the bundled, versioned local US cities dataset (zero external geocoding API calls);
  - city and state names are normalized before lookup;
  - ambiguous city names without a state code are explicitly rejected (HTTP 400);
  - resolved city coordinates are kept strictly separate from fuel-station coordinates;
  - cold cache misses still invoke the routing provider once, and cache hits invoke it zero times.
- WGS84 `[lng, lat]` order is preserved in GeoJSON.
- Projection uses EPSG:5070 with `always_xy=True`.
- Buffers are in meters, not degrees.
- Candidate station is projected to the correct route segment.
- Stations outside the corridor are excluded.
- Route loops and parallel road segments are tested or documented as limitations.
- Non-CONUS inputs (Alaska, Hawaii, US territories, and international coordinates) for either start or finish are explicitly rejected with HTTP 422 **before** calling the routing provider (`routing_api_calls == 0`), and are never silently projected into EPSG:5070.
- Access and egress values are applied exactly once per transition.

## Optimizer tests

- Start equals finish.
- Destination reachable with current fuel.
- Destination reachable only after refuelling.
- Trip below, exactly at, and above 500 theoretical miles.
- Effective leg exactly at and just above current-fuel range.
- Effective leg exactly at and just above full-tank range.
- Cheaper station reachable with current fuel (zero-purchase waypoint).
- Cheaper station reachable only after refuelling.
- No cheaper station in range: lowest-price reachable station selected.
- Equal-price tie-break is deterministic.
- No reachable forward station: infeasible plan.
- No negative or zero purchase is emitted as a fuel stop.
- Tank capacity is never exceeded.
- Detour fuel is included in consumption.
- Initial tank cost remains excluded.
- Every transition leaves non-negative fuel within tolerance.

## API/provider tests

Mock the provider; do not spend live quota in unit tests.

- Response JSON matches the locked contract in [API contract](05_API_CONTRACT.md):
  - exact top-level keys (`route`, `fuel_stops`, `waypoints`, `fuel_accounting`, `geojson`, `data_quality`, `performance`);
  - exact `route` keys (`distance_miles`, `duration_seconds`, `geometry`);
  - exact `fuel_accounting` keys (`fuel_consumed_gallons`, `en_route_gallons_purchased`, `en_route_purchase_cost`, `ending_fuel_gallons`, `initial_tank_cost_included` always `false`);
  - exact `performance` keys (`cache_hit`, `routing_api_calls`, `processing_time_ms`);
  - `fuel_stops` contains only positive-purchase stations while `waypoints` may include zero-purchase planning waypoints;
  - `geojson` is a valid GeoJSON `FeatureCollection` containing the route, start, finish, and selected `fuel_stops`.
- One provider call on cold cache miss.
- Zero provider calls on identical cache hit.
- Cache key changes when endpoint, dataset version, algorithm version, or relevant parameter changes.
- Provider timeout, 429, 5xx, malformed geometry, and no-route response are handled.
- Invalid payload, malformed coordinates, or ambiguous/unknown city input maps to 400.
- Unsupported geographic region (non-CONUS) maps to 422 with zero routing-provider calls.
- Infeasible fuel plan maps to 422 (`NO_FEASIBLE_FUEL_PLAN`).
- Empty production station index behavior:
  - Destination reachable with starting fuel -> HTTP `200`, `fuel_stops: []`, accurate accounting, explicit warning present, zero fabricated stations;
  - Destination requiring refuelling -> HTTP `422` (`NO_FEASIBLE_FUEL_PLAN`), zero fabricated stations, failed response not cached.
- Rate limit (application throttle or upstream 429) maps to 429 (`RATE_LIMIT_EXCEEDED`).
- Provider failure maps to 502/504 (`ROUTING_PROVIDER_ERROR` / `ROUTING_PROVIDER_TIMEOUT`) and missing API key returns safe 500 configuration error without leaking secrets or stack traces.

## Mandatory brute-force optimizer verification

- Implement a mandatory test module at `apps/routing/tests/test_optimizer_bruteforce.py` (or `tests/test_optimizer_bruteforce.py` if tests are placed at the repository root).
- Build a simple exhaustive reference solver for small synthetic fuel-station graphs.
- Compare the greedy optimizer's result against the exhaustive reference solver across small test cases for:
  - matching total `en_route_purchase_cost`;
  - physical feasibility (non-negative fuel within tolerance, tank capacity never exceeded, valid effective leg distances).
- Cover cases involving varying station prices, station spacing, `access_miles`/`egress_miles` distances, tank capacity limits, and destination reachability.
- Keep generated synthetic cases small enough that exhaustive enumeration runs quickly in CI and local test runs.
- Clearly distinguish this empirical verification on small synthetic graphs from a mathematical proof of correctness for all possible real-world routes.
- If a mismatch occurs, investigate and fix the greedy algorithm or document the precise assumptions under which the two approaches differ; never weaken or remove the test.
