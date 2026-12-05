# 05 — API Contract

## Endpoint

`POST /api/v1/optimize/`

## Input contract and geographic scope

### Supported region (CONUS only)

This assessment version supports the **contiguous United States (CONUS) only** and uses **EPSG:5070** for projected spatial calculations.

- Alaska, Hawaii, US territories, and non-CONUS/international coordinates are **explicitly rejected** in this version.
- Both `start` and `finish` coordinates are validated against CONUS bounds **before** calling the routing provider.
- Unsupported geographic regions return **HTTP 422** without invoking the routing provider or silently projecting coordinates into EPSG:5070.

### Input formats

Coordinate objects (`lat`, `lng` in WGS84 / EPSG:4326) are the primary input contract, with optional `vehicle` and `options` blocks:

```json
{
  "start": {"lat": 30.2672, "lng": -97.7431},
  "finish": {"lat": 32.7767, "lng": -96.7970},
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

- Unknown top-level fields, unknown `vehicle` keys, unknown `options` keys, identical endpoints, non-positive `options.corridor_miles`, and invalid `vehicle` values are explicitly rejected with HTTP 400.

- If coordinate arrays are accepted, they must use GeoJSON `[longitude, latitude]` order (never inferred).
- If city-name inputs are supported (e.g., `"San Francisco, CA"` or structured city/state):
  - Resolve them **exclusively** against the bundled, versioned local US cities dataset — **never** call an external geocoding API.
  - Normalize city and state names before lookup.
  - Reject ambiguous city names without a state code (HTTP 400).
  - Resolved city coordinates are approximate city reference points, not exact street addresses (and are completely separate from fuel-station coordinates).
  - Cold cache misses still make **one** routing-provider directions call; identical cache hits make **zero** routing-provider calls.

## Locked successful response schema

The response field names below are **locked**. Do **not** rename these fields in later implementation unless this documentation is deliberately revised first.

Top-level keys (exact):

- `route`
- `fuel_stops`
- `waypoints`
- `fuel_accounting`
- `geojson`
- `data_quality`
- `performance`

Locked nested field names:

- `route`:
  - `distance_miles`
  - `duration_seconds`
  - `geometry` (GeoJSON `LineString` in `[longitude, latitude]` order)
- `fuel_stops`: array containing **only** stations where a positive quantity of fuel is purchased (`purchase_gallons > epsilon`).
- `waypoints`: array of ordered planning waypoints along the route; **may include zero-purchase planning waypoints** (nodes traversed for routing/transition accounting where `purchase_gallons == 0`).
- `fuel_accounting`:
  - `starting_fuel_gallons`
  - `fuel_consumed_gallons`
  - `en_route_gallons_purchased`
  - `en_route_purchase_cost`
  - `ending_fuel_gallons`
  - `initial_tank_cost_included` (must always be `false` under the agreed model)
- `geojson`: valid GeoJSON `FeatureCollection` containing the route `LineString`, `start` point, `finish` point, and selected `fuel_stops`.
- `data_quality`: dataset version, coordinate provenance/quality summary, and scope metadata.
- `performance`:
  - `cache_hit`
  - `routing_api_calls`
  - `processing_time_ms`

### Illustrative complete success response

```json
{
  "route": {
    "distance_miles": 650.0,
    "duration_seconds": 34920,
    "geometry": {
      "type": "LineString",
      "coordinates": [
        [-122.4194, 37.7749],
        [-119.7871, 36.7378],
        [-117.1611, 34.1083],
        [-114.6277, 32.6927]
      ]
    }
  },
  "fuel_stops": [
    {
      "station_id": "4821",
      "name": "Example Desert Travel Center #4821",
      "address": "1450 Interstate 10 Frontage Rd",
      "city": "Blythe",
      "state": "CA",
      "lat": 33.6103,
      "lng": -114.5964,
      "route_miles": 420.0,
      "access_miles": 1.0,
      "egress_miles": 1.0,
      "retail_price_per_gallon": 3.50,
      "fuel_before_purchase_gallons": 7.80,
      "purchase_gallons": 15.30,
      "purchase_cost": 53.55,
      "fuel_after_purchase_gallons": 23.10,
      "geocode_source": "curated_highway_exit_match",
      "detour_estimate_method": "projected_perpendicular_approximation"
    }
  ],
  "waypoints": [
    {
      "station_id": "3104",
      "name": "Central Valley Fuel Plaza #3104",
      "city": "Fresno",
      "state": "CA",
      "lat": 36.7378,
      "lng": -119.7871,
      "route_miles": 180.0,
      "access_miles": 0.5,
      "egress_miles": 0.5,
      "retail_price_per_gallon": 3.89,
      "fuel_before_purchase_gallons": 31.95,
      "purchase_gallons": 0.0,
      "purchase_cost": 0.0,
      "fuel_after_purchase_gallons": 31.95,
      "is_fuel_stop": false
    },
    {
      "station_id": "4821",
      "name": "Example Desert Travel Center #4821",
      "city": "Blythe",
      "state": "CA",
      "lat": 33.6103,
      "lng": -114.5964,
      "route_miles": 420.0,
      "access_miles": 1.0,
      "egress_miles": 1.0,
      "retail_price_per_gallon": 3.50,
      "fuel_before_purchase_gallons": 7.80,
      "purchase_gallons": 15.30,
      "purchase_cost": 53.55,
      "fuel_after_purchase_gallons": 23.10,
      "is_fuel_stop": true
    }
  ],
  "fuel_accounting": {
    "starting_fuel_gallons": 50.0,
    "fuel_consumed_gallons": 65.30,
    "en_route_gallons_purchased": 15.30,
    "en_route_purchase_cost": 53.55,
    "ending_fuel_gallons": 0.0,
    "initial_tank_cost_included": false
  },
  "geojson": {
    "type": "FeatureCollection",
    "features": [
      {
        "type": "Feature",
        "properties": {
          "role": "route",
          "distance_miles": 650.0,
          "duration_seconds": 34920
        },
        "geometry": {
          "type": "LineString",
          "coordinates": [
            [-122.4194, 37.7749],
            [-119.7871, 36.7378],
            [-117.1611, 34.1083],
            [-114.6277, 32.6927]
          ]
        }
      },
      {
        "type": "Feature",
        "properties": {
          "role": "start"
        },
        "geometry": {
          "type": "Point",
          "coordinates": [-122.4194, 37.7749]
        }
      },
      {
        "type": "Feature",
        "properties": {
          "role": "finish"
        },
        "geometry": {
          "type": "Point",
          "coordinates": [-114.6277, 32.6927]
        }
      },
      {
        "type": "Feature",
        "properties": {
          "role": "fuel_stop",
          "station_id": "4821",
          "name": "Example Desert Travel Center #4821",
          "retail_price_per_gallon": 3.50,
          "purchase_gallons": 15.30,
          "purchase_cost": 53.55
        },
        "geometry": {
          "type": "Point",
          "coordinates": [-114.5964, 33.6103]
        }
      }
    ]
  },
  "data_quality": {
    "station_dataset_version": "2026-01-clean-v1",
    "geographic_scope": "CONUS_ONLY",
    "projected_crs": "EPSG:5070",
    "corridor_candidates_considered": 42,
    "unresolved_stations_excluded": true,
    "detour_distances_are_estimates": true
  },
  "performance": {
    "cache_hit": false,
    "routing_api_calls": 1,
    "processing_time_ms": 284
  }
}
```

## Empty production dataset behavior

When `data/fuel_stations_clean.csv` has zero verified coordinate-enriched stations:

- **Reachable without refuelling (`HTTP 200`):** If the approved optimizer establishes that the destination is reachable using `starting_fuel_gallons` along effective route distance, the API returns HTTP 200 with `fuel_stops: []`, valid `waypoints` (`start`, `finish`), exact `fuel_accounting`, `data_quality.verified_station_count: 0`, `data_quality.candidate_station_count: 0`, and an explicit warning in `data_quality.warnings`.
- **Refuelling required (`HTTP 422`):** If the destination cannot be reached on `starting_fuel_gallons`, the optimizer raises `NoFeasibleFuelPlan` and the API returns HTTP 422 (`NO_FEASIBLE_FUEL_PLAN`) disclosing that 0 verified stations are currently indexed in the active dataset.

## Error mapping

Structured error body: `{"error": {"code": "<STABLE_CODE>", "message": "<SAFE_MESSAGE>", "details": ...}}`.

| HTTP | Error codes | Meaning |
|---|---|---|
| 400 | `INVALID_REQUEST`, `IDENTICAL_ENDPOINTS` | Invalid payload, unknown options, malformed coordinates, invalid `[lng, lat]` order, invalid vehicle parameters, or identical endpoints |
| 422 | `UNSUPPORTED_REGION`, `NO_FEASIBLE_FUEL_PLAN` | Non-CONUS coordinates (rejected before calling routing provider) or no feasible fuel plan (including when 0 verified stations are indexed and refuelling is required) |
| 429 | `RATE_LIMIT_EXCEEDED` | Application throttle or upstream routing-provider rate limit |
| 500 | `ROUTING_CONFIGURATION_ERROR`, `INTERNAL_SERVER_ERROR` | Missing/invalid server routing configuration or unexpected internal failure (no secrets or stack traces exposed) |
| 502 | `ROUTING_PROVIDER_ERROR` | Upstream provider error status, transport error, or malformed response |
| 504 | `ROUTING_PROVIDER_TIMEOUT` | Upstream routing provider timeout |

Do not expose API keys, provider stack traces, or sensitive internal details in errors.

## Caching

Normalize coordinates before creating the cache key. Include all parameters that can change the result: vehicle model, corridor width, algorithm version, station dataset version, and routing profile. Cache only responses whose semantics are stable and whose provider/data freshness policy is understood.
