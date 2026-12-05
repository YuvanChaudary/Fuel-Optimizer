"""API exception classes, safe error responses, and DRF exception handler."""

from __future__ import annotations

import logging
from typing import Any

from django.core.exceptions import RequestDataTooBig
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    ParseError,
    Throttled,
    ValidationError,
)
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_default_exception_handler

from apps.geospatial.exceptions import (
    GeospatialError,
    InvalidCoordinateError,
    InvalidRouteGeometryError,
    UnsupportedRegionError,
)
from apps.routing.domain.exceptions import (
    FuelOptimizationError,
    InvalidFuelPurchase,
    InvalidFuelStation,
    InvalidRouteTransition,
    InvalidVehicleConfiguration,
    NoFeasibleFuelPlan,
)

logger = logging.getLogger(__name__)


class SpotterAPIError(Exception):
    """Base API-layer error with explicit HTTP status and stable error code."""

    http_status: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code: str = "INTERNAL_SERVER_ERROR"

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        http_status: int | None = None,
        details: dict[str, Any] | list[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if error_code is not None:
            self.error_code = error_code
        if http_status is not None:
            self.http_status = http_status
        self.details = details


class InvalidRequestError(SpotterAPIError):
    """Malformed request payload, coordinates, vehicle config, or options (HTTP 400)."""

    http_status = status.HTTP_400_BAD_REQUEST
    error_code = "INVALID_REQUEST"


class RateLimitExceededError(SpotterAPIError):
    """Upstream provider or local rate limit exceeded (HTTP 429)."""

    http_status = status.HTTP_429_TOO_MANY_REQUESTS
    error_code = "RATE_LIMIT_EXCEEDED"


class RoutingProviderError(SpotterAPIError):
    """Upstream routing provider failure or malformed response (HTTP 502)."""

    http_status = status.HTTP_502_BAD_GATEWAY
    error_code = "ROUTING_PROVIDER_ERROR"


class RoutingProviderTimeoutError(SpotterAPIError):
    """Upstream routing provider timed out (HTTP 504)."""

    http_status = status.HTTP_504_GATEWAY_TIMEOUT
    error_code = "ROUTING_PROVIDER_TIMEOUT"


class RoutingConfigurationError(SpotterAPIError):
    """Missing or invalid server routing configuration (HTTP 500)."""

    http_status = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code = "ROUTING_CONFIGURATION_ERROR"


def build_error_payload(
    *,
    code: str,
    message: str,
    details: dict[str, Any] | list[Any] | None = None,
) -> dict[str, Any]:
    """Build consistent safe JSON error body without sensitive internals."""
    payload: dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
        }
    }
    if details is not None:
        payload["error"]["details"] = details
    return payload


def custom_exception_handler(exc: Exception, context: dict[str, Any]) -> Response:
    """Translate domain, geospatial, routing, and DRF exceptions to locked HTTP statuses."""
    if isinstance(exc, SpotterAPIError):
        return Response(
            build_error_payload(
                code=exc.error_code,
                message=exc.message,
                details=exc.details,
            ),
            status=exc.http_status,
        )

    if isinstance(exc, UnsupportedRegionError):
        return Response(
            build_error_payload(
                code="UNSUPPORTED_REGION",
                message=str(exc),
                details={"geographic_scope": "CONUS_ONLY"},
            ),
            status=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )

    if isinstance(exc, NoFeasibleFuelPlan):
        return Response(
            build_error_payload(
                code="NO_FEASIBLE_FUEL_PLAN",
                message=str(exc),
            ),
            status=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )

    if isinstance(
        exc,
        (
            InvalidCoordinateError,
            InvalidRouteGeometryError,
            InvalidVehicleConfiguration,
            InvalidFuelStation,
            InvalidFuelPurchase,
            InvalidRouteTransition,
            RequestDataTooBig,
        ),
    ):
        return Response(
            build_error_payload(
                code="INVALID_REQUEST",
                message=str(exc),
            ),
            status=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(exc, (GeospatialError, FuelOptimizationError)):
        logger.exception("Unhandled geospatial or optimization failure")
        return Response(
            build_error_payload(
                code="INTERNAL_SERVER_ERROR",
                message="Unable to complete route fuel optimization due to an internal error.",
            ),
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    if isinstance(exc, Throttled):
        wait_seconds = getattr(exc, "wait", None)
        details = {"retry_after_seconds": wait_seconds} if wait_seconds is not None else None
        return Response(
            build_error_payload(
                code="RATE_LIMIT_EXCEEDED",
                message="Request rate limit exceeded. Please retry later.",
                details=details,
            ),
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    if isinstance(exc, (ValidationError, ParseError)):
        drf_resp = drf_default_exception_handler(exc, context)
        details = drf_resp.data if drf_resp is not None else None
        msg = "Invalid request payload or parameters."
        if isinstance(exc, ParseError):
            msg = "Malformed JSON request body."
        return Response(
            build_error_payload(
                code="INVALID_REQUEST",
                message=msg,
                details=details,
            ),
            status=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(exc, APIException):
        drf_resp = drf_default_exception_handler(exc, context)
        http_code = (
            drf_resp.status_code
            if drf_resp is not None
            else status.HTTP_500_INTERNAL_SERVER_ERROR
        )
        return Response(
            build_error_payload(
                code=getattr(exc, "default_code", "API_ERROR").upper(),
                message=str(exc.detail) if hasattr(exc, "detail") else "Request error.",
            ),
            status=http_code,
        )

    logger.exception("Unhandled exception in API view")
    return Response(
        build_error_payload(
            code="INTERNAL_SERVER_ERROR",
            message="An unexpected internal server error occurred.",
        ),
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
