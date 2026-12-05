"""OpenRouteService Directions API client for single-call route acquisition."""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import httpx
from django.conf import settings

from apps.api.exceptions import (
    RateLimitExceededError,
    RoutingConfigurationError,
    RoutingProviderError,
    RoutingProviderTimeoutError,
)
from apps.geospatial.crs import WGS84Coordinate, meters_to_miles

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProviderRouteResult:
    """Validated route response returned by the routing provider client."""

    distance_miles: float
    duration_seconds: float
    coordinates: tuple[tuple[float, float], ...]  # GeoJSON [lng, lat] order
    profile: str


class OpenRouteServiceClient:
    """HTTP client wrapping OpenRouteService Directions v2 GeoJSON endpoint."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        profile: str | None = None,
        connect_timeout_seconds: float | None = None,
        read_timeout_seconds: float | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._api_key = (
            settings.ORS_API_KEY if api_key is None else api_key
        ).strip()
        self._base_url = (
            settings.ORS_BASE_URL if base_url is None else base_url
        ).rstrip("/")
        self._profile = (
            settings.ORS_PROFILE if profile is None else profile
        ).strip() or "driving-car"
        self._connect_timeout = (
            float(settings.ORS_CONNECT_TIMEOUT_SECONDS)
            if connect_timeout_seconds is None
            else float(connect_timeout_seconds)
        )
        self._read_timeout = (
            float(settings.ORS_READ_TIMEOUT_SECONDS)
            if read_timeout_seconds is None
            else float(read_timeout_seconds)
        )
        self._http_client = http_client

    @property
    def profile(self) -> str:
        """Return configured routing profile."""
        return self._profile

    def get_directions(
        self,
        start: WGS84Coordinate,
        finish: WGS84Coordinate,
    ) -> ProviderRouteResult:
        """Execute a single directions request from ``start`` to ``finish``."""
        if not self._api_key:
            raise RoutingConfigurationError(
                "Routing provider credentials are not configured on the server."
            )

        url = f"{self._base_url}/v2/directions/{self._profile}/geojson"
        payload = {
            "coordinates": [
                [start.longitude, start.latitude],
                [finish.longitude, finish.latitude],
            ]
        }
        headers = {
            "Authorization": self._api_key,
            "Content-Type": "application/json",
            "Accept": "application/json, application/geo+json",
        }
        timeout = httpx.Timeout(
            connect=self._connect_timeout,
            read=self._read_timeout,
            write=self._read_timeout,
            pool=self._connect_timeout,
        )

        try:
            if self._http_client is not None:
                response = self._http_client.post(
                    url, json=payload, headers=headers, timeout=timeout
                )
            else:
                with httpx.Client(timeout=timeout) as client:
                    response = client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            logger.warning("Routing provider request timed out (%s).", type(exc).__name__)
            raise RoutingProviderTimeoutError(
                "Routing provider request timed out."
            ) from exc
        except httpx.RequestError as exc:
            logger.warning("Routing provider transport failure (%s).", type(exc).__name__)
            raise RoutingProviderError(
                "Failed to communicate with the upstream routing provider."
            ) from exc

        if response.status_code == 429:
            raise RateLimitExceededError(
                "Upstream routing provider rate limit exceeded."
            )
        if response.status_code >= 400:
            logger.warning(
                "Upstream routing provider returned HTTP %s.", response.status_code
            )
            raise RoutingProviderError(
                f"Upstream routing provider returned error status {response.status_code}."
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise RoutingProviderError(
                "Routing provider returned invalid JSON payload."
            ) from exc

        return parse_ors_geojson_response(data, profile=self._profile)


def _validate_positive_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RoutingProviderError(f"Malformed routing provider response: invalid {name}.")
    num = float(value)
    if not math.isfinite(num) or num <= 0.0:
        raise RoutingProviderError(f"Malformed routing provider response: non-positive {name}.")
    return num


def _validate_non_negative_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RoutingProviderError(f"Malformed routing provider response: invalid {name}.")
    num = float(value)
    if not math.isfinite(num) or num < 0.0:
        raise RoutingProviderError(f"Malformed routing provider response: negative {name}.")
    return num


def parse_ors_geojson_response(data: Any, profile: str = "driving-car") -> ProviderRouteResult:
    """Validate and normalize an OpenRouteService GeoJSON Directions response."""
    if not isinstance(data, dict):
        raise RoutingProviderError("Malformed routing provider response: expected JSON object.")

    features = data.get("features")
    if not isinstance(features, list) or not features:
        raise RoutingProviderError("Malformed routing provider response: missing route features.")

    first = features[0]
    if not isinstance(first, dict):
        raise RoutingProviderError("Malformed routing provider response: invalid feature item.")

    geometry = first.get("geometry")
    if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
        raise RoutingProviderError(
            "Malformed routing provider response: feature geometry must be a LineString."
        )

    raw_coords = geometry.get("coordinates")
    if not isinstance(raw_coords, Sequence) or isinstance(raw_coords, (str, bytes)) or len(raw_coords) < 2:
        raise RoutingProviderError(
            "Malformed routing provider response: LineString must contain at least 2 coordinates."
        )

    parsed_coords: list[tuple[float, float]] = []
    for pt in raw_coords:
        if not isinstance(pt, Sequence) or isinstance(pt, (str, bytes)) or len(pt) < 2:
            raise RoutingProviderError(
                "Malformed routing provider response: invalid coordinate entry in geometry."
            )
        lon_raw, lat_raw = pt[0], pt[1]
        if (
            isinstance(lon_raw, bool)
            or isinstance(lat_raw, bool)
            or not isinstance(lon_raw, (int, float))
            or not isinstance(lat_raw, (int, float))
        ):
            raise RoutingProviderError(
                "Malformed routing provider response: coordinate entries must be numeric."
            )
        lon, lat = float(lon_raw), float(lat_raw)
        if not math.isfinite(lon) or not math.isfinite(lat):
            raise RoutingProviderError(
                "Malformed routing provider response: coordinate entries must be finite."
            )
        parsed_coords.append((lon, lat))

    properties = first.get("properties")
    if not isinstance(properties, dict):
        raise RoutingProviderError("Malformed routing provider response: missing feature properties.")

    summary = properties.get("summary")
    if not isinstance(summary, dict):
        raise RoutingProviderError("Malformed routing provider response: missing route summary.")

    distance_meters = _validate_positive_number(summary.get("distance"), "distance")
    duration_seconds = _validate_non_negative_number(summary.get("duration"), "duration")

    return ProviderRouteResult(
        distance_miles=meters_to_miles(distance_meters),
        duration_seconds=duration_seconds,
        coordinates=tuple(parsed_coords),
        profile=profile,
    )
