# 00 — Scope and Requirements

## Objective

Build a Django REST API that accepts a USA trip's start and finish, obtains a route, identifies usable fuel stations near that route, and returns a cost-conscious refuelling plan plus map-ready geometry.

## Assessment constraints

- Timebox: three days.
- Routing provider: a free-tier provider, selected and verified during implementation.
- External routing calls: target one directions call on a cold request; identical cache hits must require zero routing calls.
- Local input resolution: coordinate-object inputs are primary; if city-name inputs are supported, resolve them locally from a bundled, versioned US cities dataset without calling an external geocoding API.
- Deliverables: GitHub repository, runnable setup, tests, Postman collection/demo, and a Loom walkthrough of no more than five minutes.
- Use the latest stable Django release available at implementation time; pin the chosen version in dependency files.

## Vehicle assumptions

| Parameter | Value |
|---|---:|
| Tank capacity | 50 US gallons |
| Starting fuel | 50 US gallons |
| Fuel efficiency | 10 miles per gallon |
| Full-tank theoretical range | 500 miles |

The 500-mile range is a theoretical maximum under the fixed 10 MPG assumption. Actual leg feasibility must use effective distance including station access and egress estimates.

## Fuel-cost assumptions

- Use the supplied CSV's `Retail Price` field.
- Deduplicate station records by `OPIS Truckstop ID`.
- For duplicate records with consistent station identity fields, use the minimum listed retail price as the selected price; document that this is an optimistic snapshot assumption.
- The CSV has no price timestamp or explicit fuel-type field. Do not imply that the price is real-time or that the dataset establishes a specific fuel grade unless the assessment materials do so.
- The vehicle starts with a full tank, but the price paid for that initial fuel is unknown and excluded.
- Report separately:
  - fuel consumed during the trip;
  - gallons purchased at selected en-route stops;
  - cost of those en-route purchases;
  - `initial_tank_cost_included: false`.

## Geographic scope

The dataset contains US records and Canadian province records. Exclude the Canadian province codes identified during CSV audit: `AB, BC, MB, NB, NS, ON, QC, SK, YT`.

For the three-day assessment implementation:

- Support the **contiguous United States (CONUS) only**.
- Use **EPSG:5070** for projected spatial calculations.
- **Reject** Alaska, Hawaii, US territories, and any non-CONUS coordinates in this version.
- Validate both start and finish coordinates before calling the routing provider and return **HTTP 422** for unsupported geographic regions.
- Do **not** silently project unsupported coordinates into EPSG:5070.
- Document this CONUS-only limitation clearly in the project README and the API contract.

A region-aware multi-projection or geodesic routing/spatial system is explicitly outside the current assessment scope.

## Non-goals for the three-day assessment

- No microservices.
- No Kafka.
- No Celery unless a demonstrated requirement appears.
- No PostGIS requirement; an in-memory spatial index is sufficient for this dataset and scope.
- No per-station external road-routing calls.
- No claim that geometric detour estimates are exact road distances.
