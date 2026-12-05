"""Fuel cost, consumption, transition-distance, and reconciliation calculations."""

from __future__ import annotations

from collections.abc import Sequence

from apps.geospatial.detour_estimator import calculate_effective_leg_distance
from apps.geospatial.exceptions import InvalidLegTransitionError
from apps.routing.domain.exceptions import (
    FuelOptimizationError,
    InvalidFuelPurchase,
    InvalidRouteTransition,
    InvalidVehicleConfiguration,
)
from apps.routing.domain.models import (
    EPSILON,
    FinishNode,
    FuelAccounting,
    FuelPurchase,
    FuelStation,
    FuelStop,
    RouteNode,
    StartNode,
    validate_finite_float,
    validate_non_negative_float,
    validate_positive_float,
)


def _as_route_node(node: RouteNode | StartNode | FuelStation | FinishNode) -> RouteNode:
    """Normalize supported node inputs to RouteNode."""
    if isinstance(node, RouteNode):
        return node
    return node.to_route_node()


def calculate_effective_leg_miles(
    current_node: RouteNode | StartNode | FuelStation | FinishNode,
    next_node: RouteNode | StartNode | FuelStation | FinishNode,
    allow_zero_progress: bool = False,
) -> float:
    """Compute effective leg miles delegating to Milestone 2's approved formula.

    Formula:
        (next.route_miles - current.route_miles) + current.egress_miles + next.access_miles

    Rejects backward progress, and rejects zero route progress unless ``allow_zero_progress``
    is explicitly True (for start == finish edge cases).
    """
    curr_rt = _as_route_node(current_node)
    next_rt = _as_route_node(next_node)

    try:
        leg_miles = calculate_effective_leg_distance(
            curr_rt.to_geospatial_node(),
            next_rt.to_geospatial_node(),
        )
    except InvalidLegTransitionError as exc:
        raise InvalidRouteTransition(str(exc)) from exc

    if not allow_zero_progress and next_rt.route_miles <= curr_rt.route_miles:
        raise InvalidRouteTransition(
            f"Non-forward transition rejected: {curr_rt.node_id} ({curr_rt.route_miles} mi) "
            f"-> {next_rt.node_id} ({next_rt.route_miles} mi)."
        )
    return leg_miles


def calculate_fuel_consumed_gallons(effective_distance_miles: float, mpg: float) -> float:
    """Compute fuel consumed in gallons from effective miles and positive finite MPG."""
    distance = validate_non_negative_float(
        effective_distance_miles, "effective_distance_miles", InvalidRouteTransition
    )
    efficiency = validate_positive_float(mpg, "mpg", InvalidVehicleConfiguration)
    return distance / efficiency


def calculate_required_purchase_gallons(
    required_leg_distance_miles: float,
    current_fuel_gallons: float,
    mpg: float,
    tank_capacity_gallons: float,
) -> float:
    """Calculate minimum non-negative gallons needed to make ``required_leg_distance_miles`` feasible."""
    distance = validate_non_negative_float(
        required_leg_distance_miles, "required_leg_distance_miles", InvalidRouteTransition
    )
    efficiency = validate_positive_float(mpg, "mpg", InvalidVehicleConfiguration)
    capacity = validate_positive_float(
        tank_capacity_gallons, "tank_capacity_gallons", InvalidVehicleConfiguration
    )
    current_fuel = validate_finite_float(
        current_fuel_gallons, "current_fuel_gallons", InvalidFuelPurchase
    )
    if current_fuel < -EPSILON:
        raise InvalidFuelPurchase(
            f"current_fuel_gallons cannot be negative, got {current_fuel_gallons}."
        )
    if current_fuel > capacity + EPSILON:
        raise InvalidFuelPurchase(
            f"current_fuel_gallons ({current_fuel}) exceeds tank_capacity_gallons ({capacity})."
        )
    normalized_fuel = min(max(0.0, current_fuel), capacity)

    if distance <= normalized_fuel * efficiency + EPSILON:
        return 0.0

    max_range = capacity * efficiency
    if distance > max_range + EPSILON:
        raise InvalidFuelPurchase(
            f"Required leg distance {distance} miles exceeds full-tank range {max_range} miles."
        )

    needed = max(0.0, distance / efficiency - normalized_fuel)
    remaining_capacity = max(0.0, capacity - normalized_fuel)
    if needed > remaining_capacity + EPSILON:
        raise InvalidFuelPurchase(
            f"Required purchase ({needed} gal) exceeds remaining tank capacity ({remaining_capacity} gal)."
        )
    return min(needed, remaining_capacity)


def calculate_fill_to_capacity_gallons(
    current_fuel_gallons: float,
    tank_capacity_gallons: float,
) -> float:
    """Calculate gallons needed to fill the tank to capacity."""
    capacity = validate_positive_float(
        tank_capacity_gallons, "tank_capacity_gallons", InvalidVehicleConfiguration
    )
    current_fuel = validate_finite_float(
        current_fuel_gallons, "current_fuel_gallons", InvalidFuelPurchase
    )
    if current_fuel < -EPSILON or current_fuel > capacity + EPSILON:
        raise InvalidFuelPurchase(
            f"current_fuel_gallons ({current_fuel}) must be in [0, {capacity}]."
        )
    normalized_fuel = min(max(0.0, current_fuel), capacity)
    fill_amount = capacity - normalized_fuel
    return 0.0 if fill_amount <= EPSILON else fill_amount


def calculate_station_purchase(
    station_id: str,
    gallons_purchased: float,
    price_per_gallon: float,
    current_fuel_gallons: float,
    tank_capacity_gallons: float,
) -> FuelPurchase:
    """Validate and price a single station purchase against remaining tank capacity."""
    capacity = validate_positive_float(
        tank_capacity_gallons, "tank_capacity_gallons", InvalidVehicleConfiguration
    )
    current_fuel = validate_finite_float(
        current_fuel_gallons, "current_fuel_gallons", InvalidFuelPurchase
    )
    if current_fuel < -EPSILON or current_fuel > capacity + EPSILON:
        raise InvalidFuelPurchase(
            f"current_fuel_gallons ({current_fuel}) must be in [0, {capacity}]."
        )
    normalized_current = min(max(0.0, current_fuel), capacity)

    gallons = validate_non_negative_float(
        gallons_purchased, "gallons_purchased", InvalidFuelPurchase, epsilon=EPSILON
    )
    price = validate_non_negative_float(
        price_per_gallon, "price_per_gallon", InvalidFuelPurchase
    )

    if normalized_current + gallons > capacity + EPSILON:
        raise InvalidFuelPurchase(
            f"Purchase of {gallons} gal at {station_id!r} with {normalized_current} gal "
            f"in tank exceeds capacity {capacity} gal."
        )

    capped_gallons = min(gallons, max(0.0, capacity - normalized_current))
    return FuelPurchase(
        station_id=station_id,
        gallons_purchased=capped_gallons,
        price_per_gallon=price,
        cost=capped_gallons * price,
    )


def build_fuel_accounting(
    starting_fuel_gallons: float,
    tank_capacity_gallons: float,
    mpg: float,
    total_effective_distance_miles: float,
    fuel_stops: Sequence[FuelStop],
    expected_ending_fuel_gallons: float | None = None,
) -> FuelAccounting:
    """Compute and verify aggregate trip fuel consumption, purchases, cost, and balance."""
    capacity = validate_positive_float(
        tank_capacity_gallons, "tank_capacity_gallons", InvalidVehicleConfiguration
    )
    efficiency = validate_positive_float(mpg, "mpg", InvalidVehicleConfiguration)
    start_fuel = validate_finite_float(
        starting_fuel_gallons, "starting_fuel_gallons", InvalidVehicleConfiguration
    )
    if start_fuel < 0.0 or start_fuel > capacity + EPSILON:
        raise InvalidVehicleConfiguration(
            f"starting_fuel_gallons ({start_fuel}) must be in [0, {capacity}]."
        )
    total_miles = validate_non_negative_float(
        total_effective_distance_miles, "total_effective_distance_miles", InvalidRouteTransition
    )

    fuel_consumed = calculate_fuel_consumed_gallons(total_miles, efficiency)

    en_route_gallons = 0.0
    en_route_cost = 0.0
    for stop in fuel_stops:
        if stop.gallons_purchased <= EPSILON:
            raise InvalidFuelPurchase(
                f"Emitted fuel stop {stop.station_id!r} must have positive purchase > EPSILON."
            )
        expected_cost = stop.gallons_purchased * stop.price_per_gallon
        if abs(stop.purchase_cost - expected_cost) > EPSILON * max(1.0, expected_cost):
            raise FuelOptimizationError(
                f"FuelStop {stop.station_id!r} purchase cost mismatch: "
                f"{stop.purchase_cost} vs {expected_cost}."
            )
        en_route_gallons += stop.gallons_purchased
        en_route_cost += expected_cost

    ending_fuel = start_fuel + en_route_gallons - fuel_consumed
    if ending_fuel < -EPSILON:
        raise FuelOptimizationError(
            f"Fuel accounting reconciliation failed: negative ending_fuel_gallons ({ending_fuel})."
        )
    if ending_fuel > capacity + EPSILON:
        raise FuelOptimizationError(
            f"Fuel accounting reconciliation failed: ending_fuel_gallons ({ending_fuel}) "
            f"exceeds tank capacity ({capacity})."
        )
    normalized_ending = 0.0 if ending_fuel < 0.0 else min(ending_fuel, capacity)

    if expected_ending_fuel_gallons is not None:
        expected_val = validate_non_negative_float(
            expected_ending_fuel_gallons,
            "expected_ending_fuel_gallons",
            FuelOptimizationError,
            epsilon=EPSILON,
        )
        if abs(normalized_ending - expected_val) > EPSILON:
            raise FuelOptimizationError(
                f"Fuel accounting reconciliation mismatch: mass balance gives "
                f"{normalized_ending} gal while step-by-step simulation gave {expected_val} gal "
                f"(tolerance EPSILON={EPSILON})."
            )

    return FuelAccounting(
        fuel_consumed_gallons=fuel_consumed,
        en_route_gallons_purchased=en_route_gallons,
        en_route_purchase_cost=en_route_cost,
        ending_fuel_gallons=normalized_ending,
        initial_tank_cost_included=False,
        total_effective_distance_miles=total_miles,
    )
