"""Service layer for Spotter fuel-stop optimization and cost accounting."""

from apps.routing.services.cost_calculator import (
    build_fuel_accounting,
    calculate_effective_leg_miles,
    calculate_fill_to_capacity_gallons,
    calculate_fuel_consumed_gallons,
    calculate_required_purchase_gallons,
    calculate_station_purchase,
)
from apps.routing.services.fuel_optimizer import (
    FuelOptimizerService,
    StepDecision,
    decide_next_step,
    optimize_fuel_plan,
)

__all__ = [
    "FuelOptimizerService",
    "StepDecision",
    "build_fuel_accounting",
    "calculate_effective_leg_miles",
    "calculate_fill_to_capacity_gallons",
    "calculate_fuel_consumed_gallons",
    "calculate_required_purchase_gallons",
    "calculate_station_purchase",
    "decide_next_step",
    "optimize_fuel_plan",
]
