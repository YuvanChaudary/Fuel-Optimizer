"""Station access/egress detour estimation and effective leg-distance contract."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from apps.geospatial.config import (
    DEFAULT_ACCESS_FACTOR,
    DEFAULT_DETOUR_ESTIMATION_METHOD,
    DEFAULT_EGRESS_FACTOR,
    METERS_PER_MILE,
)
from apps.geospatial.exceptions import InvalidDetourParameterError, InvalidLegTransitionError


@dataclass(frozen=True)
class DetourEstimate:
    """Estimated or verified access and egress distances between route and station."""

    detour_estimation_method: str
    access_factor: float
    egress_factor: float
    perpendicular_distance_meters: float
    perpendicular_distance_miles: float
    access_miles: float
    egress_miles: float
    is_verified_override: bool = False


@dataclass(frozen=True)
class RouteNode:
    """Minimal node contract for effective leg-distance transitions.

    Start and finish nodes default to zero access/egress unless explicitly specified.
    """

    node_id: str
    route_miles: float
    access_miles: float = 0.0
    egress_miles: float = 0.0
    node_type: str = "station"


def _validate_non_negative_finite(value: Any, name: str, exc_cls: type[Exception]) -> float:
    """Ensure value is a non-boolean finite float >= 0.0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise exc_cls(f"{name} must be numeric, got {type(value).__name__}.")
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < 0.0:
        raise exc_cls(f"{name} must be finite and non-negative, got {value}.")
    return numeric


def estimate_station_detour(
    perpendicular_distance_meters: float,
    access_factor: float = DEFAULT_ACCESS_FACTOR,
    egress_factor: float = DEFAULT_EGRESS_FACTOR,
    verified_access_miles: float | None = None,
    verified_egress_miles: float | None = None,
) -> DetourEstimate:
    """Estimate access and egress distances in miles from perpendicular offset in meters.

    Default model:
        offset_miles = perpendicular_distance_meters / 1609.344
        access_miles = offset_miles * access_factor
        egress_miles = offset_miles * egress_factor

    If explicit verified access/egress overrides are supplied, they are validated
    and preserved rather than replaced by geometric approximations.
    """
    perp_m = _validate_non_negative_finite(
        perpendicular_distance_meters, "perpendicular_distance_meters", InvalidDetourParameterError
    )
    a_factor = _validate_non_negative_finite(
        access_factor, "access_factor", InvalidDetourParameterError
    )
    e_factor = _validate_non_negative_finite(
        egress_factor, "egress_factor", InvalidDetourParameterError
    )

    offset_miles = perp_m / METERS_PER_MILE

    if verified_access_miles is not None:
        access_miles = _validate_non_negative_finite(
            verified_access_miles, "verified_access_miles", InvalidDetourParameterError
        )
    else:
        access_miles = offset_miles * a_factor

    if verified_egress_miles is not None:
        egress_miles = _validate_non_negative_finite(
            verified_egress_miles, "verified_egress_miles", InvalidDetourParameterError
        )
    else:
        egress_miles = offset_miles * e_factor

    has_override = verified_access_miles is not None or verified_egress_miles is not None
    if verified_access_miles is not None and verified_egress_miles is not None:
        method = "explicit_verified_override"
    elif has_override:
        method = "partial_verified_override"
    else:
        method = DEFAULT_DETOUR_ESTIMATION_METHOD

    return DetourEstimate(
        detour_estimation_method=method,
        access_factor=a_factor,
        egress_factor=e_factor,
        perpendicular_distance_meters=perp_m,
        perpendicular_distance_miles=offset_miles,
        access_miles=access_miles,
        egress_miles=egress_miles,
        is_verified_override=has_override,
    )


def calculate_effective_leg_distance(
    current_node: RouteNode,
    next_node: RouteNode,
) -> float:
    """Compute effective transition miles between two forward route nodes.

    Formula:
        effective_leg_miles =
            (next_node.route_miles - current_node.route_miles)
            + current_node.egress_miles
            + next_node.access_miles

    Applies current_node.egress_miles and next_node.access_miles exactly once.
    """
    curr_route = _validate_non_negative_finite(
        current_node.route_miles, "current_node.route_miles", InvalidLegTransitionError
    )
    next_route = _validate_non_negative_finite(
        next_node.route_miles, "next_node.route_miles", InvalidLegTransitionError
    )
    curr_egress = _validate_non_negative_finite(
        current_node.egress_miles, "current_node.egress_miles", InvalidLegTransitionError
    )
    next_access = _validate_non_negative_finite(
        next_node.access_miles, "next_node.access_miles", InvalidLegTransitionError
    )
    # Also validate unused sides so negative/non-finite node fields never sneak through.
    _validate_non_negative_finite(
        current_node.access_miles, "current_node.access_miles", InvalidLegTransitionError
    )
    _validate_non_negative_finite(
        next_node.egress_miles, "next_node.egress_miles", InvalidLegTransitionError
    )

    progress_miles = next_route - curr_route
    if progress_miles < 0.0:
        raise InvalidLegTransitionError(
            f"Backward route transition rejected: {current_node.node_id} "
            f"({curr_route} mi) -> {next_node.node_id} ({next_route} mi)."
        )

    return progress_miles + curr_egress + next_access
