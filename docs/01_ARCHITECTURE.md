# 01 — Architecture

## Request pipeline

1. Validate and normalize the start/finish input. Coordinate objects are primary; if city-name inputs are supported, resolve them locally using a bundled, versioned US cities dataset (with city/state normalization and explicit ambiguity rejection requiring a state code) — never call an external geocoding API.
2. Validate that both resolved start and finish coordinates fall within the contiguous United States (CONUS); return HTTP 422 for Alaska, Hawaii, US territories, or other non-CONUS regions before calling the routing provider.
3. Construct a deterministic cache key including normalized endpoints, vehicle settings, corridor width, algorithm version, station dataset version, and routing profile.
4. Return the cached result immediately when present (`performance.cache_hit: true`, `performance.routing_api_calls: 0`).
5. On a cache miss, request one route containing geometry, distance, and duration from the configured routing provider (`performance.routing_api_calls: 1`).
6. Decode route geometry and transform route/station coordinates into EPSG:5070 meters (`always_xy=True`).
7. Query the prebuilt station spatial index for corridor candidates.
8. Project candidates onto the route and estimate station access/egress legs.
9. Run the fuel-planning algorithm.
10. Serialize the result using the locked response schema (`route`, `fuel_stops`, `waypoints`, `fuel_accounting`, `geojson`, `data_quality`, `performance`).
11. Cache the complete successful response.

## Suggested project layout

```text
spotter-fuel-optimizer/
├── config/
│   ├── settings.py
│   ├── urls.py
│   └── wsgi.py
├── apps/
│   └── routing/
│       ├── views.py
│       ├── serializers.py
│       ├── urls.py
│       ├── clients/
│       │   └── routing_provider.py
│       ├── services/
│       │   ├── city_resolver.py          # Optional local-only US city reference lookup
│       │   ├── route_service.py
│       │   ├── station_service.py
│       │   ├── fuel_optimizer.py
│       │   └── cost_calculator.py
│       ├── domain/
│       │   ├── models.py
│       │   └── exceptions.py
│       └── tests/
│           └── test_optimizer_bruteforce.py
├── data/
│   ├── fuel-prices-for-be-assessment.csv
│   ├── fuel_stations_clean.csv
│   ├── unresolved_stations.csv
│   ├── data_quality_report.json
│   └── us_cities_reference.csv           # Bundled, versioned local dataset (if city inputs enabled)
├── scripts/
│   └── preprocess_stations.py
├── templates/
│   └── map.html
├── static/
│   └── js/map.js
├── docs/
├── .env.example
├── Dockerfile
├── requirements.txt
└── README.md
```

## Design boundaries

- `clients/` owns external HTTP calls, timeouts, authentication, and provider error translation.
- `services/` owns orchestration and application use cases.
- `domain/` owns fuel and station concepts and should not depend on Django request objects.
- `views.py` should remain thin: validate, call service, map exceptions to HTTP responses.
- Preprocessing is an offline/reproducible command, not work performed for every API request.

## Spatial index lifecycle

Build the station index from the validated enriched dataset once per process, using lazy, thread-safe initialization or a controlled startup path. Do not perform geocoding or heavy file processing in `AppConfig.ready()`.

## Cache

Use Django's cache abstraction. Redis is appropriate if available; local-memory cache is acceptable for local development and single-process demonstration. Cache successful route-and-plan responses. Include a dataset/version token so changed station data invalidates old results.

## Performance reporting

Return measured values, not targets disguised as facts, using the locked `performance` object fields: `cache_hit`, `routing_api_calls`, and `processing_time_ms`. The cold path will be dominated by the external routing request; local processing should be benchmarked.
