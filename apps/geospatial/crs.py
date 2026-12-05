"""Coordinate validation and CRS transformations (EPSG:4326 <-> EPSG:5070)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from pyproj import Transformer

from apps.geospatial.config import (
    CONUS_MAX_LAT,
    CONUS_MAX_LON,
    CONUS_MIN_LAT,
    CONUS_MIN_LON,
    CONUS_PROJECTED_CRS,
    GLOBAL_MAX_LAT,
    GLOBAL_MAX_LON,
    GLOBAL_MIN_LAT,
    GLOBAL_MIN_LON,
    METERS_PER_MILE,
    WGS84_CRS,
)
from apps.geospatial.exceptions import InvalidCoordinateError, UnsupportedRegionError


@dataclass(frozen=True)
class WGS84Coordinate:
    """Geographic coordinate in EPSG:4326 degrees ([longitude, latitude] axis order)."""

    longitude: float
    latitude: float

    def as_geojson_pair(self) -> list[float]:
        """Return coordinate in GeoJSON [longitude, latitude] order."""
        return [self.longitude, self.latitude]


@dataclass(frozen=True)
class ProjectedCoordinate:
    """Projected planar coordinate in EPSG:5070 meters."""

    x_meters: float
    y_meters: float
    crs: str = CONUS_PROJECTED_CRS


def validate_finite_number(value: Any, label: str) -> float:
    """Validate that value is a non-boolean finite real number and return as float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidCoordinateError(
            f"{label} must be a numeric value, got {type(value).__name__}."
        )
    numeric = float(value)
    if not math.isfinite(numeric):
        raise InvalidCoordinateError(f"{label} must be finite, got {value}.")
    return numeric


def validate_wgs84_coordinate(longitude: Any, latitude: Any) -> WGS84Coordinate:
    """Validate longitude/latitude as finite WGS84 coordinates in global bounds."""
    lon = validate_finite_number(longitude, "longitude")
    lat = validate_finite_number(latitude, "latitude")

    if not (GLOBAL_MIN_LON <= lon <= GLOBAL_MAX_LON):
        raise InvalidCoordinateError(
            f"longitude must be within [{GLOBAL_MIN_LON}, {GLOBAL_MAX_LON}], got {lon}."
        )
    if not (GLOBAL_MIN_LAT <= lat <= GLOBAL_MAX_LAT):
        raise InvalidCoordinateError(
            f"latitude must be within [{GLOBAL_MIN_LAT}, {GLOBAL_MAX_LAT}], got {lat}."
        )
    return WGS84Coordinate(longitude=lon, latitude=lat)


def is_within_conus_bounds(longitude: float, latitude: float) -> bool:
    """Return True if WGS84 coordinate falls within the approximate CONUS bounding box."""
    return (
        CONUS_MIN_LAT <= latitude <= CONUS_MAX_LAT
        and CONUS_MIN_LON <= longitude <= CONUS_MAX_LON
    )


def validate_conus_coordinate(longitude: Any, latitude: Any) -> WGS84Coordinate:
    """Validate a WGS84 coordinate and enforce CONUS-only bounds prior to projection."""
    coord = validate_wgs84_coordinate(longitude=longitude, latitude=latitude)
    if not is_within_conus_bounds(coord.longitude, coord.latitude):
        raise UnsupportedRegionError(
            "Coordinate falls outside the supported contiguous United States (CONUS) bounds "
            f"(lat [{CONUS_MIN_LAT}, {CONUS_MAX_LAT}], lon [{CONUS_MIN_LON}, {CONUS_MAX_LON}]): "
            f"lon={coord.longitude}, lat={coord.latitude}."
        )
    return coord


def validate_projected_coordinate(x_meters: Any, y_meters: Any) -> ProjectedCoordinate:
    """Validate finite planar coordinates in EPSG:5070 meters."""
    x = validate_finite_number(x_meters, "x_meters")
    y = validate_finite_number(y_meters, "y_meters")
    return ProjectedCoordinate(x_meters=x, y_meters=y, crs=CONUS_PROJECTED_CRS)


@lru_cache(maxsize=1)
def get_to_conus_transformer() -> Transformer:
    """Return reusable EPSG:4326 -> EPSG:5070 transformer with mandatory always_xy=True."""
    return Transformer.from_crs(WGS84_CRS, CONUS_PROJECTED_CRS, always_xy=True)


@lru_cache(maxsize=1)
def get_from_conus_transformer() -> Transformer:
    """Return reusable EPSG:5070 -> EPSG:4326 transformer with mandatory always_xy=True."""
    return Transformer.from_crs(CONUS_PROJECTED_CRS, WGS84_CRS, always_xy=True)


def project_to_conus(longitude: Any, latitude: Any) -> ProjectedCoordinate:
    """Validate CONUS WGS84 coordinates and transform to EPSG:5070 meters."""
    coord = validate_conus_coordinate(longitude=longitude, latitude=latitude)
    x_m, y_m = get_to_conus_transformer().transform(coord.longitude, coord.latitude)
    return validate_projected_coordinate(x_m, y_m)


def project_from_conus(x_meters: Any, y_meters: Any) -> WGS84Coordinate:
    """Transform EPSG:5070 meter coordinates back to WGS84 [longitude, latitude] degrees."""
    proj = validate_projected_coordinate(x_meters=x_meters, y_meters=y_meters)
    lon, lat = get_from_conus_transformer().transform(proj.x_meters, proj.y_meters)
    return validate_wgs84_coordinate(longitude=lon, latitude=lat)


def meters_to_miles(meters: float) -> float:
    """Convert meters to miles without intermediate rounding."""
    value = validate_finite_number(meters, "meters")
    return value / METERS_PER_MILE


def miles_to_meters(miles: float) -> float:
    """Convert miles to meters without intermediate rounding."""
    value = validate_finite_number(miles, "miles")
    return value * METERS_PER_MILE
