"""Request validation serializers for ``POST /api/v1/optimize/``."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from rest_framework import serializers

from apps.api.exceptions import InvalidRequestError
from apps.geospatial.crs import (
    WGS84Coordinate,
    validate_conus_coordinate,
    validate_wgs84_coordinate,
)
from apps.routing.domain.models import (
    DEFAULT_MPG,
    DEFAULT_TANK_CAPACITY_GALLONS,
    VehicleConfig,
)

DEFAULT_CORRIDOR_MILES = 3.0
ALLOWED_TOP_LEVEL_KEYS = frozenset({"start", "finish", "vehicle", "options"})
ALLOWED_ENDPOINT_DICT_KEYS = frozenset({"lat", "lng"})
ALLOWED_VEHICLE_KEYS = frozenset(
    {"mpg", "tank_capacity_gallons", "starting_fuel_gallons"}
)
ALLOWED_OPTIONS_KEYS = frozenset({"corridor_miles"})


@dataclass(frozen=True)
class ValidatedOptimizeRequest:
    """Validated and normalized API request payload."""

    start: WGS84Coordinate
    finish: WGS84Coordinate
    vehicle: VehicleConfig
    corridor_miles: float


def _ensure_numeric(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidRequestError(f"{label} must be a finite number.")
    num = float(value)
    if not math.isfinite(num):
        raise InvalidRequestError(f"{label} must be finite, got {value}.")
    return num


def _parse_wgs84_endpoint(raw: Any, field_name: str) -> WGS84Coordinate:
    """Parse either ``{"lat": ..., "lng": ...}`` or GeoJSON ``[lng, lat]`` strictly."""
    if isinstance(raw, dict):
        unknown = sorted(set(raw.keys()) - ALLOWED_ENDPOINT_DICT_KEYS)
        if unknown:
            raise InvalidRequestError(
                f"{field_name} contains unsupported keys: {', '.join(unknown)}."
            )
        if "lat" not in raw or "lng" not in raw:
            raise InvalidRequestError(
                f"{field_name} object must include both 'lat' and 'lng'."
            )
        lat = _ensure_numeric(raw["lat"], f"{field_name}.lat")
        lng = _ensure_numeric(raw["lng"], f"{field_name}.lng")
        return validate_wgs84_coordinate(longitude=lng, latitude=lat)

    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        if len(raw) != 2:
            raise InvalidRequestError(
                f"{field_name} GeoJSON coordinate array must contain exactly [lng, lat]."
            )
        lng = _ensure_numeric(raw[0], f"{field_name}[0] (lng)")
        lat = _ensure_numeric(raw[1], f"{field_name}[1] (lat)")
        return validate_wgs84_coordinate(longitude=lng, latitude=lat)

    raise InvalidRequestError(
        f"{field_name} must be a coordinate object {{'lat': ..., 'lng': ...}} or [lng, lat] array."
    )


class OptimizeRouteRequestSerializer(serializers.Serializer):
    """Strict validator rejecting unknown keys, invalid WGS84, and non-CONUS endpoints."""

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("Use parse_request() via to_internal_value().")

    def to_internal_value(self, data: Any) -> ValidatedOptimizeRequest:  # type: ignore[override]
        if not isinstance(data, dict):
            raise InvalidRequestError("Request body must be a JSON object.")

        unknown_top = sorted(set(data.keys()) - ALLOWED_TOP_LEVEL_KEYS)
        if unknown_top:
            raise InvalidRequestError(
                f"Unsupported top-level field(s): {', '.join(unknown_top)}."
            )

        if "start" not in data or data["start"] is None:
            raise InvalidRequestError("Field 'start' is required.")
        if "finish" not in data or data["finish"] is None:
            raise InvalidRequestError("Field 'finish' is required.")

        # 1. Validate WGS84 syntax/ranges (HTTP 400 on invalid lat/lng/NaN/inf/malformed).
        start_wgs = _parse_wgs84_endpoint(data["start"], "start")
        finish_wgs = _parse_wgs84_endpoint(data["finish"], "finish")

        # 2. Reject identical endpoints before routing provider calls (HTTP 400).
        if (
            abs(start_wgs.latitude - finish_wgs.latitude) <= 1e-9
            and abs(start_wgs.longitude - finish_wgs.longitude) <= 1e-9
        ):
            raise InvalidRequestError(
                "Start and finish coordinates cannot be identical.",
                error_code="IDENTICAL_ENDPOINTS",
            )

        # 3. Validate vehicle configuration using domain model (HTTP 400 on invalid values).
        raw_vehicle = data.get("vehicle")
        if raw_vehicle is None:
            vehicle = VehicleConfig()
        else:
            if not isinstance(raw_vehicle, dict):
                raise InvalidRequestError("Field 'vehicle' must be a JSON object.")
            unknown_veh = sorted(set(raw_vehicle.keys()) - ALLOWED_VEHICLE_KEYS)
            if unknown_veh:
                raise InvalidRequestError(
                    f"Unsupported vehicle field(s): {', '.join(unknown_veh)}."
                )
            mpg = (
                DEFAULT_MPG
                if "mpg" not in raw_vehicle or raw_vehicle["mpg"] is None
                else raw_vehicle["mpg"]
            )
            cap = (
                DEFAULT_TANK_CAPACITY_GALLONS
                if "tank_capacity_gallons" not in raw_vehicle
                or raw_vehicle["tank_capacity_gallons"] is None
                else raw_vehicle["tank_capacity_gallons"]
            )
            if (
                "starting_fuel_gallons" not in raw_vehicle
                or raw_vehicle["starting_fuel_gallons"] is None
            ):
                # Validate capacity first via VehicleConfig if needed, then default full tank.
                start_fuel = cap
            else:
                start_fuel = raw_vehicle["starting_fuel_gallons"]

            vehicle = VehicleConfig(
                tank_capacity_gallons=cap,
                starting_fuel_gallons=start_fuel,
                mpg=mpg,
            )

        # 4. Validate options strictly (HTTP 400 on unknown keys or non-positive corridor_miles).
        raw_options = data.get("options")
        if raw_options is None:
            corridor_miles = DEFAULT_CORRIDOR_MILES
        else:
            if not isinstance(raw_options, dict):
                raise InvalidRequestError("Field 'options' must be a JSON object.")
            unknown_opts = sorted(set(raw_options.keys()) - ALLOWED_OPTIONS_KEYS)
            if unknown_opts:
                raise InvalidRequestError(
                    f"Unsupported option(s): {', '.join(unknown_opts)}."
                )
            if "corridor_miles" not in raw_options or raw_options["corridor_miles"] is None:
                corridor_miles = DEFAULT_CORRIDOR_MILES
            else:
                corridor_miles = _ensure_numeric(
                    raw_options["corridor_miles"], "options.corridor_miles"
                )
                if corridor_miles <= 0.0:
                    raise InvalidRequestError(
                        "options.corridor_miles must be strictly positive."
                    )

        # 5. Enforce CONUS geographic scope before routing provider (HTTP 422).
        start_conus = validate_conus_coordinate(
            longitude=start_wgs.longitude, latitude=start_wgs.latitude
        )
        finish_conus = validate_conus_coordinate(
            longitude=finish_wgs.longitude, latitude=finish_wgs.latitude
        )

        return ValidatedOptimizeRequest(
            start=start_conus,
            finish=finish_conus,
            vehicle=vehicle,
            corridor_miles=corridor_miles,
        )
