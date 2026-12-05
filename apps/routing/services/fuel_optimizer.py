"""Deterministic greedy fuel-stop optimizer service (Django-independent)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from apps.routing.domain.exceptions import (
    InvalidFuelStation,
    InvalidRouteTransition,
    NoFeasibleFuelPlan,
)
from apps.routing.domain.models import (
    EPSILON,
    FinishNode,
    FuelPurchase,
    FuelStation,
    FuelStop,
    OptimizationResult,
    PlanningWaypoint,
    RouteNode,
    StartNode,
    VehicleConfig,
)
from apps.routing.services.cost_calculator import (
    build_fuel_accounting,
    calculate_effective_leg_miles,
    calculate_fill_to_capacity_gallons,
    calculate_fuel_consumed_gallons,
    calculate_required_purchase_gallons,
    calculate_station_purchase,
)


@dataclass(frozen=True)
class _ForwardCandidate:
    """Internal evaluated forward station candidate."""

    station: FuelStation
    route_node: RouteNode
    leg_miles: float


@dataclass(frozen=True)
class StepDecision:
    """Single greedy step outcome from either StartNode or a FuelStation."""

    target_node: RouteNode
    leg_miles: float
    purchase_gallons: float
    purchase_cost: float
    decision_rule: str
    is_finish_target: bool


def _validate_route_stations(
    stations: Sequence[FuelStation],
    start: StartNode,
    finish: FinishNode,
) -> tuple[FuelStation, ...]:
    """Validate station uniqueness, types, and route positions; return route-ordered tuple."""
    if finish.route_miles < start.route_miles:
        raise InvalidRouteTransition(
            f"Finish route_miles ({finish.route_miles}) cannot precede start ({start.route_miles})."
        )

    seen_ids: set[str] = set()
    validated: list[FuelStation] = []
    for station in stations:
        if not isinstance(station, FuelStation):
            raise InvalidFuelStation(
                f"Expected FuelStation instance, got {type(station).__name__}."
            )
        if station.station_id in seen_ids:
            raise InvalidFuelStation(
                f"Duplicate station_id detected along route: {station.station_id!r}."
            )
        if station.route_miles <= start.route_miles:
            raise InvalidRouteTransition(
                f"Station {station.station_id!r} at {station.route_miles} mi must be strictly "
                f"after start ({start.route_miles} mi); zero or negative progress is rejected."
            )
        if station.route_miles >= finish.route_miles:
            raise InvalidRouteTransition(
                f"Station {station.station_id!r} at {station.route_miles} mi must precede "
                f"finish ({finish.route_miles} mi); station at or past finish is rejected."
            )
        seen_ids.add(station.station_id)
        validated.append(station)

    validated.sort(key=lambda s: (s.route_miles, s.station_id))
    for prev_st, curr_st in zip(validated, validated[1:]):
        if curr_st.route_miles <= prev_st.route_miles + EPSILON:
            raise InvalidRouteTransition(
                f"Stations {prev_st.station_id!r} and {curr_st.station_id!r} share route "
                f"position {prev_st.route_miles} mi (within EPSILON={EPSILON}); zero-progress "
                f"station positions are rejected."
            )
    return tuple(validated)


def _purchase_at_station(
    station: FuelStation,
    gallons_to_buy: float,
    curr_fuel: float,
    tank_capacity: float,
) -> FuelPurchase:
    """Validate purchase and normalize sub-EPSILON residuals to zero."""
    raw = 0.0 if gallons_to_buy <= EPSILON else gallons_to_buy
    return calculate_station_purchase(
        station_id=station.station_id,
        gallons_purchased=raw,
        price_per_gallon=station.price_per_gallon,
        current_fuel_gallons=curr_fuel,
        tank_capacity_gallons=tank_capacity,
    )


def decide_next_step(
    curr_node: RouteNode,
    curr_fuel: float,
    ordered_stations: Sequence[FuelStation],
    station_nodes: dict[str, RouteNode],
    finish_rt: RouteNode,
    vehicle: VehicleConfig,
) -> StepDecision:
    """Evaluate greedy Rules 1-5 from ``curr_node`` with ``curr_fuel`` gallons."""
    avail_range = curr_fuel * vehicle.mpg
    full_range = vehicle.full_tank_range_miles
    is_start = curr_node.node_type == "start"
    allow_zero = is_start and abs(finish_rt.route_miles - curr_node.route_miles) <= EPSILON

    dist_to_finish = calculate_effective_leg_miles(
        curr_node,
        finish_rt,
        allow_zero_progress=allow_zero,
    )

    # Rule 1 — Destination reachable using current fuel (always checked first).
    if dist_to_finish <= avail_range + EPSILON:
        return StepDecision(
            target_node=finish_rt,
            leg_miles=dist_to_finish,
            purchase_gallons=0.0,
            purchase_cost=0.0,
            decision_rule="rule_1_finish_reachable",
            is_finish_target=True,
        )

    forward_candidates: list[_ForwardCandidate] = [
        _ForwardCandidate(
            station=st,
            route_node=station_nodes[st.station_id],
            leg_miles=calculate_effective_leg_miles(curr_node, station_nodes[st.station_id]),
        )
        for st in ordered_stations
        if curr_node.route_miles < st.route_miles < finish_rt.route_miles
    ]

    # Virtual start node: no station price and no purchase capability.
    if is_start:
        reachable_start = [
            c for c in forward_candidates if c.leg_miles <= avail_range + EPSILON
        ]
        if not reachable_start:
            raise NoFeasibleFuelPlan(
                f"Destination ({dist_to_finish:.3f} effective mi) exceeds starting range "
                f"({avail_range:.3f} mi) and no forward station is reachable from start."
            )
        chosen = min(
            reachable_start,
            key=lambda c: (c.station.price_per_gallon, -c.station.route_miles, c.station.station_id),
        )
        return StepDecision(
            target_node=chosen.route_node,
            leg_miles=chosen.leg_miles,
            purchase_gallons=0.0,
            purchase_cost=0.0,
            decision_rule="rule_4_start_fallback_cheapest",
            is_finish_target=False,
        )

    assert curr_node.station is not None and curr_node.price_per_gallon is not None
    curr_station = curr_node.station
    curr_price = curr_node.price_per_gallon

    # Rule 2 — Strictly cheaper forward station reachable using current fuel (zero purchase).
    rule2_candidates = [
        c
        for c in forward_candidates
        if c.station.price_per_gallon < curr_price and c.leg_miles <= avail_range + EPSILON
    ]
    if rule2_candidates:
        chosen = min(
            rule2_candidates,
            key=lambda c: (c.station.route_miles, c.leg_miles, c.station.station_id),
        )
        return StepDecision(
            target_node=chosen.route_node,
            leg_miles=chosen.leg_miles,
            purchase_gallons=0.0,
            purchase_cost=0.0,
            decision_rule="rule_2_cheaper_in_range",
            is_finish_target=False,
        )

    # Rule 3 — Nearest feasible cheaper target (strictly cheaper station or terminal finish)
    # reachable after purchasing only required fuel within tank capacity.
    rule3_candidates = [
        c
        for c in forward_candidates
        if c.station.price_per_gallon < curr_price and c.leg_miles <= full_range + EPSILON
    ]
    finish_feasible = dist_to_finish <= full_range + EPSILON
    if rule3_candidates or finish_feasible:
        if rule3_candidates:
            chosen = min(
                rule3_candidates,
                key=lambda c: (c.station.route_miles, c.leg_miles, c.station.station_id),
            )
            target_node = chosen.route_node
            target_leg = chosen.leg_miles
            is_finish_target = False
        else:
            target_node = finish_rt
            target_leg = dist_to_finish
            is_finish_target = True

        needed = calculate_required_purchase_gallons(
            required_leg_distance_miles=target_leg,
            current_fuel_gallons=curr_fuel,
            mpg=vehicle.mpg,
            tank_capacity_gallons=vehicle.tank_capacity_gallons,
        )
        purchase = _purchase_at_station(
            curr_station, needed, curr_fuel, vehicle.tank_capacity_gallons
        )
        return StepDecision(
            target_node=target_node,
            leg_miles=target_leg,
            purchase_gallons=purchase.gallons_purchased,
            purchase_cost=purchase.cost,
            decision_rule="rule_3_partial_refuel_to_cheaper",
            is_finish_target=is_finish_target,
        )

    # Rule 4 — Deterministic fallback: fill tank to capacity and pick lowest-price
    # forward station within full-tank range (farthest route_miles on ties).
    rule4_candidates = [
        c for c in forward_candidates if c.leg_miles <= full_range + EPSILON
    ]
    if not rule4_candidates:
        raise NoFeasibleFuelPlan(
            f"No forward station or finish reachable from {curr_node.node_id!r} "
            f"(route mile {curr_node.route_miles:.3f}) within full-tank range ({full_range:.3f} mi)."
        )

    chosen = min(
        rule4_candidates,
        key=lambda c: (c.station.price_per_gallon, -c.station.route_miles, c.station.station_id),
    )
    fill_gal = calculate_fill_to_capacity_gallons(curr_fuel, vehicle.tank_capacity_gallons)
    purchase = _purchase_at_station(
        curr_station, fill_gal, curr_fuel, vehicle.tank_capacity_gallons
    )
    return StepDecision(
        target_node=chosen.route_node,
        leg_miles=chosen.leg_miles,
        purchase_gallons=purchase.gallons_purchased,
        purchase_cost=purchase.cost,
        decision_rule="rule_4_fallback_cheapest_full_tank",
        is_finish_target=False,
    )


def optimize_fuel_plan(
    stations: Sequence[FuelStation],
    finish: FinishNode | float,
    vehicle: VehicleConfig | None = None,
    start: StartNode | None = None,
) -> OptimizationResult:
    """Run the deterministic next-cheaper-station greedy fuel-stop heuristic.

    Notes:
    - Uses current fuel (not always full-tank range) for immediate reachability.
    - Never purchases fuel at the virtual starting node or terminal finish node.
    - Emits only stations with ``gallons_purchased > EPSILON`` into ``fuel_stops``;
      zero-purchase visits appear in ``waypoints`` only.
    - Guarantees deterministic, physically feasible plans when feasible; does NOT
      guarantee global mathematical optimality on arbitrary multi-stop graphs.
    """
    veh = vehicle or VehicleConfig()
    start_node = start or StartNode()
    finish_node = finish if isinstance(finish, FinishNode) else FinishNode(route_miles=finish)

    ordered_stations = _validate_route_stations(stations, start_node, finish_node)
    station_nodes: dict[str, RouteNode] = {
        s.station_id: s.to_route_node() for s in ordered_stations
    }

    curr_node = start_node.to_route_node()
    finish_rt = finish_node.to_route_node()
    curr_fuel = veh.starting_fuel_gallons
    cumulative_miles = 0.0
    leg_into_curr = 0.0

    waypoints: list[PlanningWaypoint] = []
    fuel_stops: list[FuelStop] = []
    visited_states: set[tuple[str, float]] = set()
    visited_node_ids: set[str] = set()
    max_steps = len(ordered_stations) + 2
    step_count = 0

    while True:
        step_count += 1
        if step_count > max_steps:
            raise InvalidRouteTransition(
                "Optimization exceeded maximum station transitions; cycle prevented."
            )

        state_key = (curr_node.node_id, round(curr_fuel, 12))
        if state_key in visited_states or curr_node.node_id in visited_node_ids:
            raise InvalidRouteTransition(
                f"Loop or repeated planning state detected at node {curr_node.node_id!r}."
            )
        visited_states.add(state_key)
        visited_node_ids.add(curr_node.node_id)

        decision = decide_next_step(
            curr_node=curr_node,
            curr_fuel=curr_fuel,
            ordered_stations=ordered_stations,
            station_nodes=station_nodes,
            finish_rt=finish_rt,
            vehicle=veh,
        )

        departure_fuel = min(veh.tank_capacity_gallons, curr_fuel + decision.purchase_gallons)
        if decision.purchase_gallons > EPSILON and curr_node.station is not None:
            st = curr_node.station
            fuel_stops.append(
                FuelStop(
                    station_id=st.station_id,
                    station_name=st.station_name,
                    city=st.city,
                    state=st.state,
                    route_miles=st.route_miles,
                    access_miles=st.access_miles,
                    egress_miles=st.egress_miles,
                    price_per_gallon=st.price_per_gallon,
                    gallons_purchased=decision.purchase_gallons,
                    purchase_cost=decision.purchase_cost,
                    fuel_before_purchase_gallons=curr_fuel,
                    fuel_after_purchase_gallons=departure_fuel,
                    latitude=st.latitude,
                    longitude=st.longitude,
                )
            )

        waypoints.append(
            PlanningWaypoint(
                node_id=curr_node.node_id,
                node_type=curr_node.node_type,
                route_miles=curr_node.route_miles,
                access_miles=curr_node.access_miles,
                egress_miles=curr_node.egress_miles,
                leg_distance_miles=leg_into_curr,
                cumulative_effective_miles=cumulative_miles,
                fuel_on_arrival_gallons=curr_fuel,
                gallons_purchased=decision.purchase_gallons,
                fuel_on_departure_gallons=departure_fuel,
                price_per_gallon=curr_node.price_per_gallon,
                purchase_cost=decision.purchase_cost,
                decision_rule=decision.decision_rule,
            )
        )

        consumed = calculate_fuel_consumed_gallons(decision.leg_miles, veh.mpg)
        raw_next_fuel = departure_fuel - consumed
        if raw_next_fuel < -EPSILON:
            raise NoFeasibleFuelPlan(
                f"Transition {curr_node.node_id!r} -> {decision.target_node.node_id!r} "
                f"leaves negative fuel ({raw_next_fuel:.6f} gal)."
            )
        next_fuel = 0.0 if raw_next_fuel < 0.0 else raw_next_fuel
        cumulative_miles += decision.leg_miles

        if decision.is_finish_target:
            waypoints.append(
                PlanningWaypoint(
                    node_id=finish_rt.node_id,
                    node_type="finish",
                    route_miles=finish_rt.route_miles,
                    access_miles=finish_rt.access_miles,
                    egress_miles=finish_rt.egress_miles,
                    leg_distance_miles=decision.leg_miles,
                    cumulative_effective_miles=cumulative_miles,
                    fuel_on_arrival_gallons=next_fuel,
                    gallons_purchased=0.0,
                    fuel_on_departure_gallons=next_fuel,
                    price_per_gallon=None,
                    purchase_cost=0.0,
                    decision_rule="terminal_finish",
                )
            )
            curr_fuel = next_fuel
            break

        curr_fuel = next_fuel
        leg_into_curr = decision.leg_miles
        curr_node = decision.target_node

    accounting = build_fuel_accounting(
        starting_fuel_gallons=veh.starting_fuel_gallons,
        tank_capacity_gallons=veh.tank_capacity_gallons,
        mpg=veh.mpg,
        total_effective_distance_miles=cumulative_miles,
        fuel_stops=fuel_stops,
        expected_ending_fuel_gallons=curr_fuel,
    )

    return OptimizationResult(
        fuel_stops=tuple(fuel_stops),
        waypoints=tuple(waypoints),
        fuel_accounting=accounting,
        total_effective_distance_miles=cumulative_miles,
        finish_route_miles=finish_node.route_miles,
        vehicle=veh,
    )


class FuelOptimizerService:
    """Configurable service facade for deterministic fuel-stop optimization."""

    def __init__(self, default_vehicle: VehicleConfig | None = None) -> None:
        self._default_vehicle = default_vehicle or VehicleConfig()

    @property
    def default_vehicle(self) -> VehicleConfig:
        """Return default validated vehicle configuration."""
        return self._default_vehicle

    def optimize(
        self,
        stations: Sequence[FuelStation],
        finish: FinishNode | float,
        vehicle: VehicleConfig | None = None,
        start: StartNode | None = None,
    ) -> OptimizationResult:
        """Optimize fuel stops along a forward route graph."""
        return optimize_fuel_plan(
            stations=stations,
            finish=finish,
            vehicle=vehicle or self._default_vehicle,
            start=start,
        )
