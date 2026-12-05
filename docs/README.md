# Spotter Fuel Optimizer — Documentation

This folder is the implementation reference for the three-day Backend Django Engineer assessment.

## Document order

1. [Scope and requirements](00_SCOPE_AND_REQUIREMENTS.md)
2. [Architecture](01_ARCHITECTURE.md)
3. [Dataset preprocessing](02_DATA_PREPROCESSING.md)
4. [Routing and geospatial processing](03_ROUTING_AND_GEOSPATIAL.md)
5. [Fuel optimization model](04_FUEL_OPTIMIZER.md)
6. [API contract](05_API_CONTRACT.md)
7. [Testing strategy](06_TEST_PLAN.md)
8. [Three-day execution plan](07_EXECUTION_PLAN.md)
9. [Engineering review checklist](08_REVIEW_CHECKLIST.md)

## Source-of-truth rules

- The supplied CSV is the source for station names, identifiers, addresses, and retail prices.
- Coordinates are not present in the supplied CSV. A station without a verified/enough-confidence coordinate must not be treated as a routable fuel stop.
- Geographic scope for the three-day assessment is strictly the contiguous United States (CONUS) using EPSG:5070 for projected spatial calculations. Alaska, Hawaii, US territories, and non-CONUS coordinates are rejected with HTTP 422 before calling the routing provider; this limitation must be clearly documented in the project README and API contract.
- Coordinate objects (`{"lat": ..., "lng": ...}`) are the primary API input contract. If city-name inputs are supported, they must be resolved exclusively via a bundled, versioned local US cities dataset (approximate reference points, never external geocoding APIs, and never substituted for fuel-station coordinates).
- All detour distances are estimates unless separately verified using road-network routing.
- The initial tank is assumed full. Its acquisition cost is excluded from the reported en-route purchase cost (`initial_tank_cost_included: false`).
- Response field names locked in [API contract](05_API_CONTRACT.md) must not be renamed during implementation unless the documentation is deliberately revised first.
- Provider URLs, API quotas, framework versions, and free-tier limits must be verified against current official documentation during implementation.
- Do not claim latency, accuracy, coverage, or optimality that has not been measured or demonstrated; small-case brute-force verification is mandatory but is not a mathematical proof of global optimality across all real-world routes.
