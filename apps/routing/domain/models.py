"""Pure domain models for fuel optimization (Django-independent)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from apps.geospatial.detour_estimator import RouteNode as GeospatialRouteNode
from apps.routing.domain.exceptions import (
    FuelOptimizationError,
    InvalidFuelPurchase,
    InvalidFuelStation,
    InvalidRouteTransition,
    InvalidVehicleConfiguration,
)

if TYPE_CHECKING:
    from apps.geospatial.corridor import CorridorCandidate

DEFAULT_TANK_CAPACITY_GALLONS = 50.0
DEFAULT_STARTING_FUEL_GALLONS = 50.0
DEFAULT_MPG = 10.0
EPSILON = 1e-9


def validate_finite_float(
    value: Any,
    field_name: str,
    exc_cls: type[Exception],
) -> float:
    """Validate that ``value`` is a non-boolean finite float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise exc_cls(f"{field_name} must be numeric, got {type(value).__name__}.")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise exc_cls(f"{field_name} must be finite, got {value}.")
    return numeric


def validate_non_negative_float(
    value: Any,
    field_name: str,
    exc_cls: type[Exception],
    epsilon: float = 0.0,
) -> float:
    """Validate finite non-negative float, optionally normalizing tiny negative residuals."""
    numeric = validate_finite_float(value, field_name, exc_cls)
    if numeric < -epsilon:
        raise exc_cls(f"{field_name} must be non-negative, got {value}.")
    return 0.0 if numeric < 0.0 else numeric


def validate_positive_float(
    value: Any,
    field_name: str,
    exc_cls: type[Exception],
) -> float:
    """Validate finite strictly positive float."""
    numeric = validate_finite_float(value, field_name, exc_cls)
    if numeric <= 0.0:
        raise exc_cls(f"{field_name} must be strictly positive, got {value}.")
    return numeric


def validate_non_empty_id(value: Any, field_name: str, exc_cls: type[Exception]) -> str:
    """Validate non-empty identifier string."""
    if not isinstance(value, str):
        raise exc_cls(f"{field_name} must be a string, got {type(value).__name__}.")
    cleaned = value.strip()
    if not cleaned:
        raise exc_cls(f"{field_name} must not be empty.")
    return cleaned


def validate_optional_coordinates(
    latitude: Any,
    longitude: Any,
    station_id: str,
    exc_cls: type[Exception],
) -> tuple[float | None, float | None]:
    """Validate optional WGS84 coordinate pair when supplied on a station or fuel stop."""
    if latitude is None and longitude is None:
        return None, None
    if latitude is None or longitude is None:
        raise exc_cls(
            f"Station {station_id!r} must supply both latitude and longitude when either is provided."
        )
    lat = validate_finite_float(latitude, "latitude", exc_cls)
    lon = validate_finite_float(longitude, "longitude", exc_cls)
    if not (-90.0 <= lat <= 90.0):
        raise exc_cls(f"Station {station_id!r} latitude must be in [-90, 90], got {lat}.")
    if not (-180.0 <= lon <= 180.0):
        raise exc_cls(f"Station {station_id!r} longitude must be in [-180, 180], got {lon}.")
    return lat, lon


@dataclass(frozen=True)
class VehicleConfig:
    """Validated vehicle fuel and efficiency parameters."""

    tank_capacity_gallons: float = DEFAULT_TANK_CAPACITY_GALLONS
    starting_fuel_gallons: float = DEFAULT_STARTING_FUEL_GALLONS
    mpg: float = DEFAULT_MPG

    def __post_init__(self) -> None:
        capacity = validate_positive_float(
            self.tank_capacity_gallons,
            "tank_capacity_gallons",
            InvalidVehicleConfiguration,
        )
        mpg = validate_positive_float(self.mpg, "mpg", InvalidVehicleConfiguration)
        starting = validate_finite_float(
            self.starting_fuel_gallons,
            "starting_fuel_gallons",
            InvalidVehicleConfiguration,
        )
        if starting < 0.0:
            raise InvalidVehicleConfiguration(
                f"starting_fuel_gallons must be >= 0.0, got {self.starting_fuel_gallons}."
            )
        if starting > capacity + EPSILON:
            raise InvalidVehicleConfiguration(
                f"starting_fuel_gallons ({starting}) cannot exceed "
                f"tank_capacity_gallons ({capacity})."
            )
        normalized_starting = min(starting, capacity)

        object.__setattr__(self, "tank_capacity_gallons", capacity)
        object.__setattr__(self, "starting_fuel_gallons", normalized_starting)
        object.__setattr__(self, "mpg", mpg)

    @property
    def full_tank_range_miles(self) -> float:
        """Theoretical full-tank driving range in miles."""
        return self.tank_capacity_gallons * self.mpg

    @property
    def starting_range_miles(self) -> float:
        """Immediate driving range from starting fuel in miles."""
        return self.starting_fuel_gallons * self.mpg


@dataclass(frozen=True)
class FuelStation:
    """Validated fuel station positioned along a route with access/egress detours."""

    station_id: str
    route_miles: float
    price_per_gallon: float
    access_miles: float = 0.0
    egress_miles: float = 0.0
    station_name: str = ""
    city: str = ""
    state: str = ""
    latitude: float | None = None
    longitude: float | None = None
    perpendicular_distance_miles: float | None = None
    detour_estimation_method: str = ""

    def __post_init__(self) -> None:
        sid = validate_non_empty_id(self.station_id, "station_id", InvalidFuelStation)
        r_miles = validate_non_negative_float(
            self.route_miles, "route_miles", InvalidFuelStation
        )
        price = validate_non_negative_float(
            self.price_per_gallon, "price_per_gallon", InvalidFuelStation
        )
        access = validate_non_negative_float(
            self.access_miles, "access_miles", InvalidFuelStation
        )
        egress = validate_non_negative_float(
            self.egress_miles, "egress_miles", InvalidFuelStation
        )
        lat, lon = validate_optional_coordinates(
            self.latitude, self.longitude, sid, InvalidFuelStation
        )

        object.__setattr__(self, "station_id", sid)
        object.__setattr__(self, "route_miles", r_miles)
        object.__setattr__(self, "price_per_gallon", price)
        object.__setattr__(self, "access_miles", access)
        object.__setattr__(self, "egress_miles", egress)
        object.__setattr__(self, "latitude", lat)
        object.__setattr__(self, "longitude", lon)

    @classmethod
    def from_corridor_candidate(cls, candidate: CorridorCandidate) -> FuelStation:
        """Construct a FuelStation from an approved Milestone 2 CorridorCandidate."""
        return cls(
            station_id=candidate.station_id,
            route_miles=candidate.route_miles,
            price_per_gallon=candidate.station.retail_price,
            access_miles=candidate.access_miles,
            egress_miles=candidate.egress_miles,
            station_name=candidate.station.name,
            city=candidate.station.city,
            state=candidate.station.state,
            latitude=candidate.station.latitude,
            longitude=candidate.station.longitude,
            perpendicular_distance_miles=candidate.perpendicular_distance_miles,
            detour_estimation_method=candidate.detour_estimate.detour_estimation_method,
        )

    def to_route_node(self) -> RouteNode:
        """Convert this station into a generic RouteNode."""
        return RouteNode(
            node_id=self.station_id,
            node_type="station",
            route_miles=self.route_miles,
            access_miles=self.access_miles,
            egress_miles=self.egress_miles,
            price_per_gallon=self.price_per_gallon,
            station=self,
        )


@dataclass(frozen=True)
class StartNode:
    """Virtual starting position with no station identity or fuel price."""

    node_id: str = "start"
    route_miles: float = 0.0
    access_miles: float = 0.0
    egress_miles: float = 0.0

    def __post_init__(self) -> None:
        nid = validate_non_empty_id(self.node_id, "node_id", InvalidRouteTransition)
        r_miles = validate_non_negative_float(
            self.route_miles, "route_miles", InvalidRouteTransition
        )
        access = validate_non_negative_float(
            self.access_miles, "access_miles", InvalidRouteTransition
        )
        egress = validate_non_negative_float(
            self.egress_miles, "egress_miles", InvalidRouteTransition
        )
        object.__setattr__(self, "node_id", nid)
        object.__setattr__(self, "route_miles", r_miles)
        object.__setattr__(self, "access_miles", access)
        object.__setattr__(self, "egress_miles", egress)

    def to_route_node(self) -> RouteNode:
        """Convert virtual start node into a RouteNode."""
        return RouteNode(
            node_id=self.node_id,
            node_type="start",
            route_miles=self.route_miles,
            access_miles=self.access_miles,
            egress_miles=self.egress_miles,
            price_per_gallon=None,
            station=None,
        )


@dataclass(frozen=True)
class FinishNode:
    """Terminal destination node (no purchasable fuel; conceptual 0 terminal price)."""

    route_miles: float
    node_id: str = "finish"
    access_miles: float = 0.0
    egress_miles: float = 0.0

    def __post_init__(self) -> None:
        nid = validate_non_empty_id(self.node_id, "node_id", InvalidRouteTransition)
        r_miles = validate_non_negative_float(
            self.route_miles, "route_miles", InvalidRouteTransition
        )
        access = validate_non_negative_float(
            self.access_miles, "access_miles", InvalidRouteTransition
        )
        egress = validate_non_negative_float(
            self.egress_miles, "egress_miles", InvalidRouteTransition
        )
        object.__setattr__(self, "node_id", nid)
        object.__setattr__(self, "route_miles", r_miles)
        object.__setattr__(self, "access_miles", access)
        object.__setattr__(self, "egress_miles", egress)

    def to_route_node(self) -> RouteNode:
        """Convert terminal finish node into a RouteNode."""
        return RouteNode(
            node_id=self.node_id,
            node_type="finish",
            route_miles=self.route_miles,
            access_miles=self.access_miles,
            egress_miles=self.egress_miles,
            price_per_gallon=None,
            station=None,
        )


@dataclass(frozen=True)
class RouteNode:
    """Unified validated node contract bridging Milestone 2 geospatial transitions."""

    node_id: str
    node_type: Literal["start", "station", "finish"]
    route_miles: float
    access_miles: float = 0.0
    egress_miles: float = 0.0
    price_per_gallon: float | None = None
    station: FuelStation | None = None

    def __post_init__(self) -> None:
        nid = validate_non_empty_id(self.node_id, "node_id", InvalidRouteTransition)
        if self.node_type not in ("start", "station", "finish"):
            raise InvalidRouteTransition(f"Invalid node_type: {self.node_type!r}.")
        r_miles = validate_non_negative_float(
            self.route_miles, "route_miles", InvalidRouteTransition
        )
        access = validate_non_negative_float(
            self.access_miles, "access_miles", InvalidRouteTransition
        )
        egress = validate_non_negative_float(
            self.egress_miles, "egress_miles", InvalidRouteTransition
        )
        if self.node_type == "station":
            if self.price_per_gallon is None:
                raise InvalidFuelStation(
                    f"Station node {nid!r} requires a valid price_per_gallon."
                )
            price = validate_non_negative_float(
                self.price_per_gallon, "price_per_gallon", InvalidFuelStation
            )
            object.__setattr__(self, "price_per_gallon", price)
        else:
            if self.price_per_gallon is not None:
                raise InvalidRouteTransition(
                    f"Non-station node {nid!r} ({self.node_type}) cannot carry a fuel price."
                )

        object.__setattr__(self, "node_id", nid)
        object.__setattr__(self, "route_miles", r_miles)
        object.__setattr__(self, "access_miles", access)
        object.__setattr__(self, "egress_miles", egress)

    def to_geospatial_node(self) -> GeospatialRouteNode:
        """Convert to Milestone 2 GeospatialRouteNode without duplicating transition logic."""
        return GeospatialRouteNode(
            node_id=self.node_id,
            route_miles=self.route_miles,
            access_miles=self.access_miles,
            egress_miles=self.egress_miles,
            node_type=self.node_type,
        )


@dataclass(frozen=True)
class FuelPurchase:
    """Validated single fuel purchase quantity and cost at a real station."""

    station_id: str
    gallons_purchased: float
    price_per_gallon: float
    cost: float

    def __post_init__(self) -> None:
        sid = validate_non_empty_id(self.station_id, "station_id", InvalidFuelPurchase)
        gallons = validate_non_negative_float(
            self.gallons_purchased, "gallons_purchased", InvalidFuelPurchase
        )
        price = validate_non_negative_float(
            self.price_per_gallon, "price_per_gallon", InvalidFuelPurchase
        )
        cost = validate_non_negative_float(self.cost, "cost", InvalidFuelPurchase)
        object.__setattr__(self, "station_id", sid)
        object.__setattr__(self, "gallons_purchased", gallons)
        object.__setattr__(self, "price_per_gallon", price)
        object.__setattr__(self, "cost", cost)


@dataclass(frozen=True)
class FuelStop:
    """Emitted fuel stop representing a strictly positive purchase (gallons > EPSILON)."""

    station_id: str
    station_name: str
    city: str
    state: str
    route_miles: float
    access_miles: float
    egress_miles: float
    price_per_gallon: float
    gallons_purchased: float
    purchase_cost: float
    fuel_before_purchase_gallons: float
    fuel_after_purchase_gallons: float
    latitude: float | None = None
    longitude: float | None = None

    def __post_init__(self) -> None:
        sid = validate_non_empty_id(self.station_id, "station_id", InvalidFuelPurchase)
        gallons = validate_finite_float(
            self.gallons_purchased, "gallons_purchased", InvalidFuelPurchase
        )
        if gallons <= EPSILON:
            raise InvalidFuelPurchase(
                f"FuelStop {sid!r} must have gallons_purchased > EPSILON ({EPSILON}), "
                f"got {gallons}."
            )
        validate_non_negative_float(
            self.price_per_gallon, "price_per_gallon", InvalidFuelPurchase
        )
        validate_non_negative_float(
            self.purchase_cost, "purchase_cost", InvalidFuelPurchase
        )
        lat, lon = validate_optional_coordinates(
            self.latitude, self.longitude, sid, InvalidFuelPurchase
        )
        object.__setattr__(self, "station_id", sid)
        object.__setattr__(self, "gallons_purchased", gallons)
        object.__setattr__(self, "latitude", lat)
        object.__setattr__(self, "longitude", lon)


@dataclass(frozen=True)
class PlanningWaypoint:
    """Ordered node in the full planned itinerary (includes start, zero-purchase stops, finish)."""

    node_id: str
    node_type: Literal["start", "station", "finish"]
    route_miles: float
    access_miles: float
    egress_miles: float
    leg_distance_miles: float
    cumulative_effective_miles: float
    fuel_on_arrival_gallons: float
    gallons_purchased: float
    fuel_on_departure_gallons: float
    price_per_gallon: float | None
    purchase_cost: float
    decision_rule: str

    def __post_init__(self) -> None:
        nid = validate_non_empty_id(self.node_id, "node_id", InvalidRouteTransition)
        if self.node_type not in ("start", "station", "finish"):
            raise InvalidRouteTransition(f"Invalid waypoint node_type: {self.node_type!r}.")
        r_miles = validate_non_negative_float(
            self.route_miles, "route_miles", InvalidRouteTransition
        )
        access = validate_non_negative_float(
            self.access_miles, "access_miles", InvalidRouteTransition
        )
        egress = validate_non_negative_float(
            self.egress_miles, "egress_miles", InvalidRouteTransition
        )
        leg = validate_non_negative_float(
            self.leg_distance_miles, "leg_distance_miles", InvalidRouteTransition
        )
        cum = validate_non_negative_float(
            self.cumulative_effective_miles,
            "cumulative_effective_miles",
            InvalidRouteTransition,
        )
        fuel_arr = validate_non_negative_float(
            self.fuel_on_arrival_gallons,
            "fuel_on_arrival_gallons",
            InvalidFuelPurchase,
            epsilon=EPSILON,
        )
        purchased = validate_non_negative_float(
            self.gallons_purchased,
            "gallons_purchased",
            InvalidFuelPurchase,
            epsilon=EPSILON,
        )
        fuel_dep = validate_non_negative_float(
            self.fuel_on_departure_gallons,
            "fuel_on_departure_gallons",
            InvalidFuelPurchase,
            epsilon=EPSILON,
        )
        if fuel_dep < fuel_arr - EPSILON:
            raise InvalidFuelPurchase(
                f"Waypoint {nid!r} fuel_on_departure_gallons ({fuel_dep}) cannot be less than "
                f"fuel_on_arrival_gallons ({fuel_arr})."
            )
        cost = validate_non_negative_float(
            self.purchase_cost, "purchase_cost", InvalidFuelPurchase, epsilon=EPSILON
        )
        if self.node_type == "station":
            if self.price_per_gallon is None:
                raise InvalidFuelStation(
                    f"Station waypoint {nid!r} requires a valid price_per_gallon."
                )
            price: float | None = validate_non_negative_float(
                self.price_per_gallon, "price_per_gallon", InvalidFuelStation
            )
        else:
            if self.price_per_gallon is not None:
                raise InvalidRouteTransition(
                    f"Non-station waypoint {nid!r} ({self.node_type}) cannot have a fuel price."
                )
            if purchased > EPSILON:
                raise InvalidFuelPurchase(
                    f"Non-station waypoint {nid!r} ({self.node_type}) cannot record a fuel purchase."
                )
            price = None
        rule = validate_non_empty_id(
            self.decision_rule, "decision_rule", InvalidRouteTransition
        )

        object.__setattr__(self, "node_id", nid)
        object.__setattr__(self, "route_miles", r_miles)
        object.__setattr__(self, "access_miles", access)
        object.__setattr__(self, "egress_miles", egress)
        object.__setattr__(self, "leg_distance_miles", leg)
        object.__setattr__(self, "cumulative_effective_miles", cum)
        object.__setattr__(self, "fuel_on_arrival_gallons", fuel_arr)
        object.__setattr__(self, "gallons_purchased", purchased)
        object.__setattr__(self, "fuel_on_departure_gallons", fuel_dep)
        object.__setattr__(self, "price_per_gallon", price)
        object.__setattr__(self, "purchase_cost", cost)
        object.__setattr__(self, "decision_rule", rule)


@dataclass(frozen=True)
class FuelAccounting:
    """Locked fuel accounting breakdown excluding initial tank cost."""

    fuel_consumed_gallons: float
    en_route_gallons_purchased: float
    en_route_purchase_cost: float
    ending_fuel_gallons: float
    initial_tank_cost_included: bool = False
    total_effective_distance_miles: float = 0.0

    def __post_init__(self) -> None:
        if self.initial_tank_cost_included is not False:
            raise FuelOptimizationError(
                "initial_tank_cost_included must always be False under the agreed model."
            )
        consumed = validate_non_negative_float(
            self.fuel_consumed_gallons, "fuel_consumed_gallons", FuelOptimizationError
        )
        purchased = validate_non_negative_float(
            self.en_route_gallons_purchased,
            "en_route_gallons_purchased",
            FuelOptimizationError,
        )
        cost = validate_non_negative_float(
            self.en_route_purchase_cost, "en_route_purchase_cost", FuelOptimizationError
        )
        ending = validate_non_negative_float(
            self.ending_fuel_gallons,
            "ending_fuel_gallons",
            FuelOptimizationError,
            epsilon=EPSILON,
        )
        dist = validate_non_negative_float(
            self.total_effective_distance_miles,
            "total_effective_distance_miles",
            FuelOptimizationError,
        )
        object.__setattr__(self, "fuel_consumed_gallons", consumed)
        object.__setattr__(self, "en_route_gallons_purchased", purchased)
        object.__setattr__(self, "en_route_purchase_cost", cost)
        object.__setattr__(self, "ending_fuel_gallons", ending)
        object.__setattr__(self, "total_effective_distance_miles", dist)

    def to_dict(self) -> dict[str, Any]:
        """Serialize locked API `fuel_accounting` keys."""
        return {
            "fuel_consumed_gallons": self.fuel_consumed_gallons,
            "en_route_gallons_purchased": self.en_route_gallons_purchased,
            "en_route_purchase_cost": self.en_route_purchase_cost,
            "ending_fuel_gallons": self.ending_fuel_gallons,
            "initial_tank_cost_included": False,
        }


@dataclass(frozen=True)
class OptimizationResult:
    """Complete deterministic output of fuel-stop optimization."""

    fuel_stops: tuple[FuelStop, ...]
    waypoints: tuple[PlanningWaypoint, ...]
    fuel_accounting: FuelAccounting
    total_effective_distance_miles: float
    finish_route_miles: float
    vehicle: VehicleConfig
    strategy_name: str = "deterministic_next_cheaper_greedy"
    is_globally_optimal_guaranteed: bool = False
