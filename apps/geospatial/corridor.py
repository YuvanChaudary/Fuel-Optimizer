"""Route corridor candidate filtering using EPSG:5070 buffer and STRtree."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

from apps.geospatial.config import (
    DEFAULT_ACCESS_FACTOR,
    DEFAULT_CORRIDOR_MILES,
    DEFAULT_EGRESS_FACTOR,
)
from apps.geospatial.crs import WGS84Coordinate, miles_to_meters
from apps.geospatial.detour_estimator import DetourEstimate, estimate_station_detour
from apps.geospatial.exceptions import InvalidDetourParameterError
from apps.geospatial.route_geometry import (
    ProjectedRoute,
    project_station_onto_route,
    validate_and_project_route,
)
from apps.geospatial.spatial_index import StationRecord, StationSpatialIndex


@dataclass(frozen=True)
class CorridorCandidate:
    """A fuel station retained inside the projected route corridor."""

    station: StationRecord
    station_id: str
    route_miles: float
    route_distance_meters: float
    perpendicular_distance_miles: float
    perpendicular_distance_meters: float
    normalized_position: float
    projected_route_point: WGS84Coordinate
    access_miles: float
    egress_miles: float
    detour_estimate: DetourEstimate


@dataclass(frozen=True)
class CorridorQueryResult:
    """Result of querying a route corridor against a StationSpatialIndex."""

    route: ProjectedRoute
    corridor_miles: float
    corridor_meters: float
    indexed_station_count: int
    bounding_box_candidate_count: int
    candidates: tuple[CorridorCandidate, ...]
    query_time_ms: float
    message: str


def _validate_non_negative_corridor_miles(corridor_miles: float) -> float:
    """Validate corridor width in miles."""
    if isinstance(corridor_miles, bool) or not isinstance(corridor_miles, (int, float)):
        raise InvalidDetourParameterError(
            f"corridor_miles must be numeric, got {type(corridor_miles).__name__}."
        )
    value = float(corridor_miles)
    if not math.isfinite(value) or value < 0.0:
        raise InvalidDetourParameterError(
            f"corridor_miles must be finite and non-negative, got {corridor_miles}."
        )
    return value


def query_route_corridor(
    route_geometry: Any,
    spatial_index: StationSpatialIndex,
    corridor_miles: float = DEFAULT_CORRIDOR_MILES,
    access_factor: float = DEFAULT_ACCESS_FACTOR,
    egress_factor: float = DEFAULT_EGRESS_FACTOR,
) -> CorridorQueryResult:
    """Find and order fuel-station candidates within ``corridor_miles`` of a route.

    Pipeline:
    1. Validate and project route geometry into EPSG:5070 meters.
    2. Convert ``corridor_miles`` to meters (``corridor_miles * 1609.344``).
    3. Build projected corridor buffer geometry in meters.
    4. Query the STRtree using the corridor envelope (bounding box).
    5. Perform an exact projected geometric distance/containment check on each
       bounding-box candidate.
    6. Linear-reference retained candidates onto the route and estimate
       ``access_miles`` and ``egress_miles``.
    7. Deduplicate by ``station_id`` and sort deterministically by
       ``(route_miles, perpendicular_distance_miles, station_id)``.
    """
    start_ns = time.perf_counter_ns()
    valid_corridor_miles = _validate_non_negative_corridor_miles(corridor_miles)
    corridor_meters = miles_to_meters(valid_corridor_miles)
    projected_route = validate_and_project_route(route_geometry)

    if spatial_index.is_empty:
        elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000.0
        return CorridorQueryResult(
            route=projected_route,
            corridor_miles=valid_corridor_miles,
            corridor_meters=corridor_meters,
            indexed_station_count=0,
            bounding_box_candidate_count=0,
            candidates=(),
            query_time_ms=elapsed_ms,
            message="No stations are currently indexed; returning empty corridor candidate list.",
        )

    corridor_polygon = projected_route.projected_linestring.buffer(corridor_meters)
    bbox_candidates = spatial_index.query(corridor_polygon.envelope)

    candidates_by_id: dict[str, CorridorCandidate] = {}
    for indexed_station in bbox_candidates:
        # Exact geometric check: never treat an STRtree bounding-box hit as confirmed.
        distance_meters = float(
            projected_route.projected_linestring.distance(indexed_station.projected_point)
        )
        if distance_meters > corridor_meters and not corridor_polygon.covers(
            indexed_station.projected_point
        ):
            continue

        projection = project_station_onto_route(indexed_station, projected_route)
        detour = estimate_station_detour(
            perpendicular_distance_meters=projection.perpendicular_distance_meters,
            access_factor=access_factor,
            egress_factor=egress_factor,
        )

        station_id = indexed_station.station.station_id
        candidate = CorridorCandidate(
            station=indexed_station.station,
            station_id=station_id,
            route_miles=projection.route_miles,
            route_distance_meters=projection.route_distance_meters,
            perpendicular_distance_miles=projection.perpendicular_distance_miles,
            perpendicular_distance_meters=projection.perpendicular_distance_meters,
            normalized_position=projection.normalized_position,
            projected_route_point=projection.projected_route_point_wgs84,
            access_miles=detour.access_miles,
            egress_miles=detour.egress_miles,
            detour_estimate=detour,
        )
        candidates_by_id[station_id] = candidate

    ordered = tuple(
        sorted(
            candidates_by_id.values(),
            key=lambda c: (c.route_miles, c.perpendicular_distance_miles, c.station_id),
        )
    )

    elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000.0
    return CorridorQueryResult(
        route=projected_route,
        corridor_miles=valid_corridor_miles,
        corridor_meters=corridor_meters,
        indexed_station_count=spatial_index.count,
        bounding_box_candidate_count=len(bbox_candidates),
        candidates=ordered,
        query_time_ms=elapsed_ms,
        message=f"Found {len(ordered)} station(s) within {valid_corridor_miles} miles.",
    )
