"""Configurable Django cache service for successful route-optimization responses."""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from django.conf import settings
from django.core.cache import cache

from apps.geospatial.crs import WGS84Coordinate
from apps.geospatial.spatial_index import DatasetFingerprint
from apps.routing.domain.models import VehicleConfig


def _canonical_float(value: float) -> float:
    """Return canonical float preserving full precision and normalizing -0.0 to 0.0."""
    num = float(value)
    return 0.0 if num == 0.0 else num


def _normalize_coord(coord: WGS84Coordinate) -> tuple[float, float]:
    """Preserve full validated coordinate precision while normalizing -0.0 to 0.0."""
    return (_canonical_float(coord.latitude), _canonical_float(coord.longitude))


def _normalize_base_url(base_url: str) -> str:
    """Normalize routing provider base URL (whitespace, scheme/hostname casing, trailing slashes).

    Preserves case-sensitive path components, URL userinfo credentials, ports, and query strings.
    """
    cleaned = base_url.strip()
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned)
    if parsed.scheme and parsed.netloc:
        host = (parsed.hostname or "").lower()
        if ":" in host:
            host = f"[{host}]"
        userinfo = ""
        if parsed.username is not None:
            userinfo = parsed.username
            if parsed.password is not None:
                userinfo = f"{userinfo}:{parsed.password}"
            userinfo = f"{userinfo}@"
        port = f":{parsed.port}" if parsed.port is not None else ""
        normalized_netloc = f"{userinfo}{host}{port}"
        return urlunsplit(
            (
                parsed.scheme.lower(),
                normalized_netloc,
                parsed.path.rstrip("/"),
                parsed.query,
                "",
            )
        )
    return cleaned.rstrip("/").lower()


def build_optimization_cache_key(
    *,
    start: WGS84Coordinate,
    finish: WGS84Coordinate,
    vehicle: VehicleConfig,
    corridor_miles: float,
    dataset_fingerprint: DatasetFingerprint,
    algorithm_version: str | None = None,
    routing_profile: str | None = None,
    routing_base_url: str | None = None,
) -> str:
    """Build deterministic cache key capturing all parameters that affect optimization output."""
    algo_ver = (
        algorithm_version
        if algorithm_version is not None
        else getattr(settings, "OPTIMIZER_ALGORITHM_VERSION", "greedy-next-cheaper-v1")
    )
    profile = (
        routing_profile
        if routing_profile is not None
        else getattr(settings, "ORS_PROFILE", "driving-car")
    )
    raw_base_url = (
        routing_base_url
        if routing_base_url is not None
        else getattr(settings, "ORS_BASE_URL", "https://api.heigit.org/openrouteservice")
    )

    key_payload = {
        "start": _normalize_coord(start),
        "finish": _normalize_coord(finish),
        "vehicle": {
            "mpg": _canonical_float(vehicle.mpg),
            "tank_capacity_gallons": _canonical_float(vehicle.tank_capacity_gallons),
            "starting_fuel_gallons": _canonical_float(vehicle.starting_fuel_gallons),
        },
        "corridor_miles": _canonical_float(corridor_miles),
        "dataset": {
            "dataset_path": dataset_fingerprint.dataset_path,
            "mtime_ns": dataset_fingerprint.mtime_ns,
            "size_bytes": dataset_fingerprint.size_bytes,
            "dataset_version": dataset_fingerprint.dataset_version,
            "projected_crs": dataset_fingerprint.projected_crs,
        },
        "algorithm_version": algo_ver,
        "routing_profile": profile.strip().lower(),
        "routing_base_url": _normalize_base_url(raw_base_url),
    }
    serialized = json.dumps(key_payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    return f"spotter:optimize:v1:{digest}"


class OptimizationCacheService:
    """Wrapper around Django's configured cache ensuring deep-copied immutable entries."""

    def __init__(self, ttl_seconds: int | None = None) -> None:
        self._ttl_seconds = (
            int(getattr(settings, "OPTIMIZER_CACHE_TTL_SECONDS", 3600))
            if ttl_seconds is None
            else int(ttl_seconds)
        )

    @property
    def ttl_seconds(self) -> int:
        """Return configured cache TTL in seconds."""
        return self._ttl_seconds

    def get(self, cache_key: str) -> dict[str, Any] | None:
        """Return a deep copy of a cached response dict if present, else None."""
        cached = cache.get(cache_key)
        if cached is None:
            return None
        return copy.deepcopy(cached)

    def set(self, cache_key: str, response_payload: dict[str, Any]) -> None:
        """Cache a deep copy of a successful optimization response payload."""
        cache.set(cache_key, copy.deepcopy(response_payload), timeout=self._ttl_seconds)
