"""Domain exceptions for fuel-stop optimization (independent of Django)."""


class FuelOptimizationError(Exception):
    """Base exception for all fuel optimization domain errors."""


class InvalidVehicleConfiguration(FuelOptimizationError):
    """Raised when tank capacity, starting fuel, or MPG is invalid."""


class InvalidFuelStation(FuelOptimizationError):
    """Raised when fuel station identity, price, route position, or detours are invalid."""


class InvalidFuelPurchase(FuelOptimizationError):
    """Raised when a fuel purchase quantity or cost violates physical or numeric constraints."""


class InvalidRouteTransition(FuelOptimizationError):
    """Raised when a route transition violates forward progress, distance, or loop constraints."""


class NoFeasibleFuelPlan(FuelOptimizationError):
    """Raised when no physically feasible route-fueling plan reaches the destination."""
