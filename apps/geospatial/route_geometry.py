"""Route geometry validation, EPSG:5070 projection, and linear referencing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from shapely import LineString, Point

from apps.geospatial.crs import (
    ProjectedCoordinate,
    WGS84Coordinate,
    meters_to_miles,
    project_from_conus,
    project_to_conus,
    validate_conus_coordinate,
    validate_projected_coordinate,
)
from apps.geospatial.exceptions import InvalidRouteGeometryError
from apps.geospatial.spatial_index import IndexedStation


@dataclass(frozen=True)
class ProjectedRoute:
    """Validated route represented in both original WGS84 and projected EPSG:5070 meters."""

    wgs84_linestring: LineString
    projected_linestring: LineString
    length_meters: float
    length_miles: float


@dataclass(frozen=True)
class RouteProjectionResult:
    """Linear-referencing projection of a station point onto a projected route."""

    route_distance_meters: float
    route_miles: float
    perpendicular_distance_meters: float
    perpendicular_distance_miles: float
    normalized_position: float
    projected_route_point_conus: ProjectedCoordinate
    projected_route_point_wgs84: WGS84Coordinate


def _extract_wgs84_coordinates(route_input: Any) -> list[WGS84Coordinate]:
    """Extract and validate [longitude, latitude] coordinate sequence from route input."""
    if isinstance(route_input, LineString):
        if route_input.is_empty:
            raise InvalidRouteGeometryError("Route LineString must not be empty.")
        raw_coords = list(route_input.coords)
    elif isinstance(route_input, Sequence) and not isinstance(route_input, (str, bytes)):
        raw_coords = list(route_input)
    else:
        raise InvalidRouteGeometryError(
            "Route geometry must be a Shapely LineString or a sequence of [lon, lat] pairs."
        )

    if len(raw_coords) < 2:
        raise InvalidRouteGeometryError(
            f"Route geometry must contain at least 2 coordinates, got {len(raw_coords)}."
        )

    validated: list[WGS84Coordinate] = []
    for idx, item in enumerate(raw_coords):
        if not isinstance(item, Sequence) or isinstance(item, (str, bytes)) or len(item) < 2:
            raise InvalidRouteGeometryError(
                f"Route coordinate at index {idx} must be a [longitude, latitude] pair."
            )
        # Enforce 2D or ignore Z? Reject malformed >3 or non-numeric; take [0]=lon, [1]=lat.
        if len(item) > 3:
            raise InvalidRouteGeometryError(
                f"Route coordinate at index {idx} has unexpected dimension {len(item)}."
            )
        # Validate WGS84 and CONUS bounds; UnsupportedRegionError propagates cleanly for non-CONUS.
        coord = validate_conus_coordinate(longitude=item[0], latitude=item[1])
        validated.append(coord)

    return validated


def validate_and_project_route(route_input: Any) -> ProjectedRoute:
    """Validate a WGS84 route LineString/sequence and transform it to EPSG:5070 meters."""
    if isinstance(route_input, ProjectedRoute):
        return route_input

    wgs84_coords = _extract_wgs84_coordinates(route_input)
    wgs84_line = LineString([(c.longitude, c.latitude) for c in wgs84_coords])
    if wgs84_line.is_empty or not wgs84_line.is_valid:
        # Note: self-intersecting loops can still have is_valid=True in Shapely for LineStrings,
        # whereas NaN/empty/degenerate geometries fail here.
        raise InvalidRouteGeometryError("Route geometry is invalid or empty.")

    projected_pairs: list[tuple[float, float]] = []
    for coord in wgs84_coords:
        proj = project_to_conus(longitude=coord.longitude, latitude=coord.latitude)
        projected_pairs.append((proj.x_meters, proj.y_meters))

    projected_line = LineString(projected_pairs)
    length_meters = float(projected_line.length)
    length_miles = meters_to_miles(length_meters)

    return ProjectedRoute(
        wgs84_linestring=wgs84_line,
        projected_linestring=projected_line,
        length_meters=length_meters,
        length_miles=length_miles,
    )


def _coerce_projected_point(station_geometry: Point | IndexedStation | ProjectedCoordinate) -> Point:
    """Normalize supported station point types into a finite EPSG:5070 Shapely Point."""
    if isinstance(station_geometry, IndexedStation):
        return station_geometry.projected_point
    if isinstance(station_geometry, ProjectedCoordinate):
        validate_projected_coordinate(station_geometry.x_meters, station_geometry.y_meters)
        return Point(station_geometry.x_meters, station_geometry.y_meters)
    if isinstance(station_geometry, Point):
        if station_geometry.is_empty:
            raise InvalidRouteGeometryError("Station point geometry must not be empty.")
        validate_projected_coordinate(station_geometry.x, station_geometry.y)
        return station_geometry
    raise InvalidRouteGeometryError(
        f"Expected Point, IndexedStation, or ProjectedCoordinate, got {type(station_geometry).__name__}."
    )


def project_station_onto_route(
    station_geometry: Point | IndexedStation | ProjectedCoordinate,
    projected_route: ProjectedRoute,
) -> RouteProjectionResult:
    """Project a station onto the EPSG:5070 route using Shapely linear referencing.

    For routes containing loops or nearby parallel segments, Shapely's
    ``LineString.project()`` returns the along-route distance to the nearest
    projected point on the route (earliest position on exact ties). This is a
    geometric nearest-point projection, not verified road-network access.
    """
    station_point = _coerce_projected_point(station_geometry)
    route_line = projected_route.projected_linestring

    along_meters = float(route_line.project(station_point))
    projected_point = route_line.interpolate(along_meters)
    perp_meters = float(station_point.distance(projected_point))

    route_miles = meters_to_miles(along_meters)
    perp_miles = meters_to_miles(perp_meters)
    normalized_pos = (
        along_meters / projected_route.length_meters
        if projected_route.length_meters > 0.0
        else 0.0
    )

    conus_pt = ProjectedCoordinate(
        x_meters=float(projected_point.x),
        y_meters=float(projected_point.y),
    )
    wgs84_pt = project_from_conus(conus_pt.x_meters, conus_pt.y_meters)

    return RouteProjectionResult(
        route_distance_meters=along_meters,
        route_miles=route_miles,
        perpendicular_distance_meters=perp_meters,
        perpendicular_distance_miles=perp_miles,
        normalized_position=normalized_pos,
        projected_route_point_conus=conus_pt,
        projected_route_point_wgs84=wgs84_pt,
    )
