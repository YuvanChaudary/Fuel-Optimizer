"""Domain exceptions for the Spotter geospatial engine."""


class GeospatialError(Exception):
    """Base exception for all geospatial domain errors."""


class InvalidCoordinateError(GeospatialError):
    """Raised when a coordinate is non-numeric, non-finite, or out of WGS84 range."""


class UnsupportedRegionError(GeospatialError):
    """Raised when coordinates fall outside the supported CONUS bounds."""


class InvalidRouteGeometryError(GeospatialError):
    """Raised when a route geometry is empty, malformed, or lacks two valid points."""


class InvalidDetourParameterError(GeospatialError):
    """Raised when corridor width or detour estimation parameters are invalid."""


class InvalidLegTransitionError(GeospatialError):
    """Raised when a route leg transition has negative progress or invalid distances."""


class StationDatasetError(GeospatialError):
    """Raised when the clean station dataset is missing or fails schema validation."""
