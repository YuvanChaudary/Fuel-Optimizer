"""Configuration constants and settings for the Spotter geospatial engine."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from apps.geospatial.exceptions import InvalidDetourParameterError

WGS84_CRS = "EPSG:4326"
CONUS_PROJECTED_CRS = "EPSG:5070"

# Exact international mile in meters.
METERS_PER_MILE = 1609.344

# Approximate contiguous United States (CONUS) rectangular bounding box (WGS84 degrees).
# Consistent with Milestone 1 preprocessing; not a state-polygon or land-boundary check.
CONUS_MIN_LAT = 24.396308
CONUS_MAX_LAT = 49.384358
CONUS_MIN_LON = -124.848974
CONUS_MAX_LON = -66.885444

GLOBAL_MIN_LAT = -90.0
GLOBAL_MAX_LAT = 90.0
GLOBAL_MIN_LON = -180.0
GLOBAL_MAX_LON = 180.0

DEFAULT_CORRIDOR_MILES = 3.0
DEFAULT_ACCESS_FACTOR = 1.0
DEFAULT_EGRESS_FACTOR = 1.0
DEFAULT_DETOUR_ESTIMATION_METHOD = "symmetric_perpendicular_offset_approximation"
DEFAULT_CLEAN_STATIONS_PATH = Path("data/fuel_stations_clean.csv")


@dataclass(frozen=True)
class GeospatialConfig:
    """Immutable configuration for geospatial projection, corridor, and detours."""

    wgs84_crs: str = WGS84_CRS
    projected_crs: str = CONUS_PROJECTED_CRS
    corridor_miles: float = DEFAULT_CORRIDOR_MILES
    access_factor: float = DEFAULT_ACCESS_FACTOR
    egress_factor: float = DEFAULT_EGRESS_FACTOR
    clean_stations_path: Path = DEFAULT_CLEAN_STATIONS_PATH

    def __post_init__(self) -> None:
        import math

        for name, value in (
            ("corridor_miles", self.corridor_miles),
            ("access_factor", self.access_factor),
            ("egress_factor", self.egress_factor),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise InvalidDetourParameterError(f"{name} must be numeric, got {type(value).__name__}.")
            if not math.isfinite(float(value)) or float(value) < 0.0:
                raise InvalidDetourParameterError(f"{name} must be finite and non-negative, got {value}.")
