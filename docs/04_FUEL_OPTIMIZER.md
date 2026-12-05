# 04 — Fuel Optimizer

## Model constants

```python
MPG = 10.0
TANK_CAPACITY_GAL = 50.0
STARTING_FUEL_GAL = 50.0
MAX_FULL_TANK_RANGE_MILES = MPG * TANK_CAPACITY_GAL  # 500 miles
```

Use a small numeric tolerance for floating-point comparisons. Keep units explicit in variable names.

## Node model

Each node has:

- stable ID;
- route distance in miles;
- price per gallon (fuel stations only);
- `access_miles`;
- `egress_miles`;
- type: start, station, or finish.

The finish is a terminal node with no purchase. Its zero price can be used as a sentinel to represent “no more fuel purchases needed after reaching the destination”; it is not a real fuel price.

## Effective transition

For forward nodes `u` and `v`:

```text
leg_miles = (v.route_miles - u.route_miles)
            + u.egress_miles
            + v.access_miles
required_gallons = leg_miles / MPG
```

Reject backward transitions and transitions that exceed current fuel or tank capacity.

## Decision strategy

Use a next-cheaper-station greedy strategy under the fixed-MPG, fixed-capacity, linear-price model:

1. If the finish is reachable with current fuel, finish without buying.
2. Find the nearest forward node with a strictly lower price that is reachable using current fuel. If found, travel to it without buying at the current node. It is a planning waypoint; it is not automatically an emitted refuelling stop.
3. Otherwise, find the nearest forward lower-price node reachable after buying enough fuel, subject to the 50-gallon capacity. If found, buy only enough to reach it.
4. If no lower-price node is reachable on a full tank, choose the lowest-price forward node reachable on a full tank; break equal-price ties deterministically (farthest along-route position is a reasonable policy). Buy enough to reach the selected target, up to capacity.
5. If no forward station or finish is reachable, return a no-feasible-plan result.

Every transition must be checked using `current.egress_miles + target.access_miles`. A cheaper target discovered by a scan must still pass a fresh reachability check at the point where the transition is made.

## State transition

After travelling from `u` to `v`:

```text
fuel_after_arrival = fuel_before_departure - effective_leg_miles / MPG
```

At a station, purchase:

```text
purchase_gallons = max(0, target_fuel_gallons - fuel_after_arrival)
```

Enforce:

```text
0 <= purchase_gallons <= TANK_CAPACITY_GAL - fuel_after_arrival
```

Only emit a refuelling stop if `purchase_gallons` is greater than the configured epsilon. A waypoint with zero purchase still affects the transition through its access/egress distances.

## Fuel accounting

Report independently using the locked `fuel_accounting` contract fields:

- `fuel_consumed_gallons` (from total effective trip miles at 10 MPG);
- `en_route_gallons_purchased`;
- `en_route_purchase_cost`;
- `ending_fuel_gallons`;
- `initial_tank_cost_included` (always `false` under the agreed model).

Total effective trip miles may also be reported as an internal/diagnostic metric, but do not equate en-route purchase cost with total trip fuel expenditure.

## Numerical example

Start at route mile 0 with 50 gallons. Station A is at route mile 100; Station B at 190; finish at 200. Both stations have 1.5 miles access and 1.5 miles egress. Then:

- Start → A: 100 + 1.5 = 101.5 miles.
- A → B: 90 + 1.5 + 1.5 = 93 miles.
- B → finish: 10 + 1.5 = 11.5 miles.
- Total effective distance: 206 miles.
- Fuel consumed at 10 MPG: 20.6 gallons.
- Starting fuel remaining: 29.4 gallons.

This verifies transition accounting only; it does not by itself validate a station purchase decision.

## Mandatory brute-force verification

Empirical comparison against an exhaustive reference solver is **mandatory** in this assessment:

- Add a mandatory test module at `apps/routing/tests/test_optimizer_bruteforce.py` (or `tests/test_optimizer_bruteforce.py` if tests are rooted at the repository top level).
- Implement a simple exhaustive reference solver for small synthetic fuel-station graphs.
- Compare the greedy optimizer's output against the exhaustive reference solver across generated and curated small cases:
  - assert matching total `en_route_purchase_cost` (within floating-point tolerance);
  - verify full physical feasibility (non-negative fuel within tolerance on every arrival/departure, tank capacity never exceeded, valid effective leg transitions).
- Cover cases varying:
  - station prices (including ties, monotonic sequences, and local minima);
  - station spacing (short legs, legs near full-tank range);
  - `access_miles` and `egress_miles` detours (including asymmetric and zero-purchase waypoint detours);
  - tank capacity constraints (50 gallons / 500 theoretical miles);
  - destination reachability (direct reachability, multi-stop, and infeasible gaps).
- Keep synthetic graphs small enough (e.g., 1 to 5 stations) that exhaustive enumeration completes quickly during standard test runs.
- If a mismatch is discovered between the greedy optimizer and the exhaustive solver, investigate and fix the greedy algorithm or explicitly document the precise assumptions under which the two approaches differ. Never weaken or delete the test to mask a discrepancy.

## Milestone 3 implementation details (`apps/routing/`)

The Django-independent optimization domain and service layer is implemented across:

- **`apps/routing/domain/exceptions.py`**: `FuelOptimizationError`, `InvalidVehicleConfiguration`, `InvalidFuelStation`, `InvalidFuelPurchase`, `InvalidRouteTransition`, `NoFeasibleFuelPlan`.
- **`apps/routing/domain/models.py`**: Constants `DEFAULT_TANK_CAPACITY_GALLONS = 50.0`, `DEFAULT_STARTING_FUEL_GALLONS = 50.0`, `DEFAULT_MPG = 10.0`, and `EPSILON = 1e-9`; immutable validated dataclasses `VehicleConfig`, `FuelStation` (including `from_corridor_candidate()`), `StartNode` (virtual, no station ID or price), `FinishNode` (terminal, no purchase), `RouteNode`, `FuelPurchase`, `FuelStop`, `PlanningWaypoint`, `FuelAccounting` (`initial_tank_cost_included = False`), and `OptimizationResult`.
- **`apps/routing/services/cost_calculator.py`**: Centralizes consumption, `calculate_required_purchase_gallons`, `calculate_fill_to_capacity_gallons`, `calculate_station_purchase`, `build_fuel_accounting` reconciliation, and delegates `calculate_effective_leg_miles` to Milestone 2's `calculate_effective_leg_distance` while rejecting zero/negative progress on normal forward hops.
- **`apps/routing/services/fuel_optimizer.py`**: Implements `decide_next_step`, `optimize_fuel_plan`, and `FuelOptimizerService` with explicit `Rule 1`..`Rule 5` ordering, Rule 3 target-selection priority (nearest feasible cheaper station before terminal finish), runtime `visited_states` / `visited_node_ids` loop prevention, and positive-purchase emission (`gallons_purchased > EPSILON`). Under non-negative station detours (`access + egress >= 0`) from a virtual `StartNode` applying full-range min-price selection, intermediate higher-price stations are bypassed directly; `Rule 2` remains enforced in `decide_next_step` for arbitrary `(station, current_fuel)` evaluations.

## Verification and brute-force methodology

- **`tests/test_optimizer.py`**: Validates inputs (`NaN`/`inf`/negative/over-capacity), exact range and capacity boundaries (`500.0` vs `500.001` vs `499.999` miles, `200.0` miles at `20.0` gal), Rules 1–5, loop prevention, zero-purchase waypoints, and detour accounting.
- **`tests/test_optimizer_bruteforce.py`**: Implements `solve_exhaustive_reference()` completely independently of `apps/routing/services/`, enumerating event-based candidate purchases (`req_to_forward_station`, `req_to_finish`, `fill_to_capacity`) across small 1–5 station synthetic graphs. For continuous linear fuel purchasing with fixed station prices and linear consumption, optimal decisions occur at these event quantities.

## Scope, dataset limits, and claim

This is a practical deterministic greedy heuristic for the stated simplified model—it is **not** guaranteed to produce the global mathematical minimum cost on all multi-stop routes (for example, choosing a cheaper per-gallon station with a large detour penalty over a slightly pricier on-route station). The supplied fuel-price dataset provides no price timestamp or fuel-grade field, so prices must not be presented as live prices or tied to a specific grade. Furthermore, until verified station coordinates are supplied via `data/station_coordinates_verified.csv`, Milestone 3 tests run exclusively on synthetic station graphs. The mandatory brute-force verification provides empirical confidence on small synthetic graphs under the stated model, not a global optimality proof for real-world routes.
