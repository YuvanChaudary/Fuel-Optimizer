"""Pure domain models and exceptions for fuel optimization (Django-independent)."""

from apps.routing.domain.exceptions import (
    FuelOptimizationError,
    InvalidFuelPurchase,
    InvalidFuelStation,
    InvalidRouteTransition,
    InvalidVehicleConfiguration,
    NoFeasibleFuelPlan,
)
from apps.routing.domain.models import (
    DEFAULT_MPG,
    DEFAULT_STARTING_FUEL_GALLONS,
    DEFAULT_TANK_CAPACITY_GALLONS,
    EPSILON,
    FinishNode,
    FuelAccounting,
    FuelPurchase,
    FuelStation,
    FuelStop,
    OptimizationResult,
    PlanningWaypoint,
    RouteNode,
    StartNode,
    VehicleConfig,
)

__all__ = [
    "DEFAULT_MPG",
    "DEFAULT_STARTING_FUEL_GALLONS",
    "DEFAULT_TANK_CAPACITY_GALLONS",
    "EPSILON",
    "FinishNode",
    "FuelAccounting",
    "FuelOptimizationError",
    "FuelPurchase",
    "FuelStation",
    "FuelStop",
    "InvalidFuelPurchase",
    "InvalidFuelStation",
    "InvalidRouteTransition",
    "InvalidVehicleConfiguration",
    "NoFeasibleFuelPlan",
    "OptimizationResult",
    "PlanningWaypoint",
    "RouteNode",
    "StartNode",
    "VehicleConfig",
]
