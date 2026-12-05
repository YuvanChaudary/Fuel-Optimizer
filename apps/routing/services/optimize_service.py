"""API orchestration service connecting cache, routing, geospatial, and optimizer layers."""

from __future__ import annotations

import time
from typing import Any

from django.conf import settings

from apps.api.exceptions import InvalidRequestError
from apps.api.serializers import ValidatedOptimizeRequest
from apps.geospatial.config import GeospatialConfig
from apps.geospatial.corridor import CorridorCandidate, query_route_corridor
from apps.geospatial.spatial_index import (
    SpatialIndexManager,
    StationSpatialIndex,
    compute_dataset_fingerprint,
    get_station_spatial_index,
)
from apps.routing.domain.exceptions import NoFeasibleFuelPlan
from apps.routing.domain.models import (
    EPSILON,
    FinishNode,
    FuelStation,
    FuelStop,
    OptimizationResult,
    PlanningWaypoint,
)
from apps.routing.services.cache_service import (
    OptimizationCacheService,
    build_optimization_cache_key,
)
from apps.routing.services.fuel_optimizer import optimize_fuel_plan
from apps.routing.services.routing_provider import (
    OpenRouteServiceClient,
    ProviderRouteResult,
)


def _round_optional(value: float | None, ndigits: int) -> float | None:
    return None if value is None else round(value, ndigits)


def _filter_interior_forward_stations(
    corridor_candidates: tuple[CorridorCandidate, ...],
    finish_route_miles: float,
) -> tuple[list[FuelStation], dict[str, CorridorCandidate], int]:
    """Keep strictly interior forward candidates and deduplicate equal-milepost projections."""
    candidates_by_milepost: dict[float, CorridorCandidate] = {}
    meta_by_id: dict[str, CorridorCandidate] = {}
    skipped_endpoint_clamped = 0

    for cand in corridor_candidates:
        if cand.route_miles <= EPSILON or cand.route_miles >= finish_route_miles - EPSILON:
            skipped_endpoint_clamped += 1
            continue
        meta_by_id[cand.station_id] = cand

        # If two distinct corridor stations project to the exact same milepost (within EPSILON),
        # deterministically keep the cheaper/closer candidate to preserve strict forward ordering.
        bucket = round(cand.route_miles, 8)
        existing = candidates_by_milepost.get(bucket)
        if existing is None:
            candidates_by_milepost[bucket] = cand
        else:
            cand_rank = (
                cand.station.retail_price,
                cand.perpendicular_distance_miles,
                cand.station_id,
            )
            exist_rank = (
                existing.station.retail_price,
                existing.perpendicular_distance_miles,
                existing.station_id,
            )
            if cand_rank < exist_rank:
                candidates_by_milepost[bucket] = cand

    ordered = sorted(
        candidates_by_milepost.values(),
        key=lambda c: (c.route_miles, c.perpendicular_distance_miles, c.station_id),
    )
    stations = [FuelStation.from_corridor_candidate(c) for c in ordered]
    return stations, meta_by_id, skipped_endpoint_clamped


def _serialize_fuel_stop(
    stop: FuelStop,
    candidate: CorridorCandidate | None,
) -> dict[str, Any]:
    return {
        "station_id": stop.station_id,
        "name": stop.station_name,
        "address": candidate.station.address if candidate is not None else "",
        "city": stop.city,
        "state": stop.state,
        "lat": _round_optional(stop.latitude, 6),
        "lng": _round_optional(stop.longitude, 6),
        "route_miles": round(stop.route_miles, 4),
        "access_miles": round(stop.access_miles, 4),
        "egress_miles": round(stop.egress_miles, 4),
        "retail_price_per_gallon": round(stop.price_per_gallon, 4),
        "fuel_before_purchase_gallons": round(stop.fuel_before_purchase_gallons, 4),
        "purchase_gallons": round(stop.gallons_purchased, 4),
        "purchase_cost": round(stop.purchase_cost, 2),
        "fuel_after_purchase_gallons": round(stop.fuel_after_purchase_gallons, 4),
        "geocode_source": candidate.station.geocode_source if candidate is not None else "",
        "detour_estimate_method": (
            candidate.detour_estimate.detour_estimation_method
            if candidate is not None
            else ""
        ),
    }


def _serialize_waypoint(
    wp: PlanningWaypoint,
    candidate: CorridorCandidate | None,
    req: ValidatedOptimizeRequest,
) -> dict[str, Any]:
    if wp.node_type == "start":
        lat: float | None = req.start.latitude
        lng: float | None = req.start.longitude
        name = "Route Start"
        city = ""
        state = ""
        station_id: str | None = None
    elif wp.node_type == "finish":
        lat = req.finish.latitude
        lng = req.finish.longitude
        name = "Route Finish"
        city = ""
        state = ""
        station_id = None
    else:
        station_id = wp.node_id
        lat = candidate.station.latitude if candidate is not None else None
        lng = candidate.station.longitude if candidate is not None else None
        name = candidate.station.name if candidate is not None else wp.node_id
        city = candidate.station.city if candidate is not None else ""
        state = candidate.station.state if candidate is not None else ""

    return {
        "node_id": wp.node_id,
        "node_type": wp.node_type,
        "station_id": station_id,
        "name": name,
        "city": city,
        "state": state,
        "lat": _round_optional(lat, 6),
        "lng": _round_optional(lng, 6),
        "route_miles": round(wp.route_miles, 4),
        "access_miles": round(wp.access_miles, 4),
        "egress_miles": round(wp.egress_miles, 4),
        "leg_distance_miles": round(wp.leg_distance_miles, 4),
        "cumulative_effective_miles": round(wp.cumulative_effective_miles, 4),
        "retail_price_per_gallon": _round_optional(wp.price_per_gallon, 4),
        "fuel_before_purchase_gallons": round(wp.fuel_on_arrival_gallons, 4),
        "purchase_gallons": round(wp.gallons_purchased, 4),
        "purchase_cost": round(wp.purchase_cost, 2),
        "fuel_after_purchase_gallons": round(wp.fuel_on_departure_gallons, 4),
        "is_fuel_stop": wp.node_type == "station" and wp.gallons_purchased > EPSILON,
        "decision_rule": wp.decision_rule,
    }


def _build_geojson_feature_collection(
    *,
    req: ValidatedOptimizeRequest,
    provider_route: ProviderRouteResult,
    serialized_stops: list[dict[str, Any]],
) -> dict[str, Any]:
    features: list[dict[str, Any]] = [
        {
            "type": "Feature",
            "properties": {
                "role": "route",
                "distance_miles": round(provider_route.distance_miles, 4),
                "duration_seconds": round(provider_route.duration_seconds, 2),
            },
            "geometry": {
                "type": "LineString",
                "coordinates": [
                    [round(lon, 6), round(lat, 6)]
                    for lon, lat in provider_route.coordinates
                ],
            },
        },
        {
            "type": "Feature",
            "properties": {"role": "start"},
            "geometry": {
                "type": "Point",
                "coordinates": [round(req.start.longitude, 6), round(req.start.latitude, 6)],
            },
        },
        {
            "type": "Feature",
            "properties": {"role": "finish"},
            "geometry": {
                "type": "Point",
                "coordinates": [round(req.finish.longitude, 6), round(req.finish.latitude, 6)],
            },
        },
    ]

    for stop in serialized_stops:
        if stop["lng"] is not None and stop["lat"] is not None:
            features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "role": "fuel_stop",
                        "station_id": stop["station_id"],
                        "name": stop["name"],
                        "retail_price_per_gallon": stop["retail_price_per_gallon"],
                        "purchase_gallons": stop["purchase_gallons"],
                        "purchase_cost": stop["purchase_cost"],
                    },
                    "geometry": {
                        "type": "Point",
                        "coordinates": [stop["lng"], stop["lat"]],
                    },
                }
            )

    return {
        "type": "FeatureCollection",
        "features": features,
    }


class OptimizeRouteService:
    """Orchestrates cache, single-call routing, spatial corridor search, and fuel optimization."""

    def __init__(
        self,
        *,
        routing_client: OpenRouteServiceClient | None = None,
        cache_service: OptimizationCacheService | None = None,
        index_manager: SpatialIndexManager | None = None,
    ) -> None:
        self._routing_client = routing_client or OpenRouteServiceClient()
        self._cache_service = cache_service or OptimizationCacheService()
        self._index_manager = index_manager

    def _get_spatial_index(self) -> StationSpatialIndex:
        csv_path = settings.CLEAN_STATIONS_CSV_PATH
        dataset_version = getattr(settings, "STATION_DATASET_VERSION", "")
        if self._index_manager is not None:
            return self._index_manager.get_index(
                csv_path=csv_path,
                dataset_version=dataset_version,
            )
        return get_station_spatial_index(
            csv_path=csv_path,
            dataset_version=dataset_version,
        )

    def optimize(self, req: ValidatedOptimizeRequest) -> dict[str, Any]:
        """Execute end-to-end route fuel optimization and return canonical response JSON."""
        start_ns = time.perf_counter_ns()
        spatial_index = self._get_spatial_index()
        fingerprint = spatial_index.fingerprint or compute_dataset_fingerprint(
            csv_path=settings.CLEAN_STATIONS_CSV_PATH,
            dataset_version=getattr(settings, "STATION_DATASET_VERSION", ""),
        )

        cache_key = build_optimization_cache_key(
            start=req.start,
            finish=req.finish,
            vehicle=req.vehicle,
            corridor_miles=req.corridor_miles,
            dataset_fingerprint=fingerprint,
            routing_profile=self._routing_client.profile,
        )

        cached = self._cache_service.get(cache_key)
        if cached is not None:
            elapsed_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000.0, 2)
            cached["performance"] = {
                "cache_hit": True,
                "routing_api_calls": 0,
                "processing_time_ms": elapsed_ms,
            }
            return cached

        # Cache miss: make exactly ONE routing-provider call.
        provider_route = self._routing_client.get_directions(req.start, req.finish)
        routing_calls = 1

        corridor_result = query_route_corridor(
            route_geometry=provider_route.coordinates,
            spatial_index=spatial_index,
            corridor_miles=req.corridor_miles,
        )

        if corridor_result.route.length_miles <= EPSILON:
            raise InvalidRequestError(
                "Route geometry has zero length.",
                error_code="INVALID_ROUTE",
            )

        stations, candidates_by_id, skipped_clamped = _filter_interior_forward_stations(
            corridor_result.candidates,
            corridor_result.route.length_miles,
        )

        try:
            optimization: OptimizationResult = optimize_fuel_plan(
                stations=stations,
                finish=FinishNode(route_miles=corridor_result.route.length_miles),
                vehicle=req.vehicle,
            )
        except NoFeasibleFuelPlan as exc:
            if spatial_index.is_empty:
                raise NoFeasibleFuelPlan(
                    f"{exc} Currently 0 verified stations are available in the active "
                    f"production station dataset; refuelling plans require verified station coordinates."
                ) from exc
            raise

        serialized_stops = [
            _serialize_fuel_stop(stop, candidates_by_id.get(stop.station_id))
            for stop in optimization.fuel_stops
        ]
        serialized_waypoints = [
            _serialize_waypoint(wp, candidates_by_id.get(wp.node_id), req)
            for wp in optimization.waypoints
        ]

        warnings: list[str] = []
        if spatial_index.is_empty:
            warnings.append(
                "No verified fuel stations are currently available in the production station "
                "dataset; this route was feasible without refuelling."
            )
        if skipped_clamped > 0:
            warnings.append(
                f"Excluded {skipped_clamped} corridor station(s) projecting onto start/finish boundaries."
            )
        warnings.append(
            "Fuel prices do not include live timestamps or verified fuel grades, "
            "and access/egress detours are geometric approximations."
        )

        acc = optimization.fuel_accounting
        geojson = _build_geojson_feature_collection(
            req=req,
            provider_route=provider_route,
            serialized_stops=serialized_stops,
        )

        elapsed_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000.0, 2)
        response_payload: dict[str, Any] = {
            "route": {
                "distance_miles": round(provider_route.distance_miles, 4),
                "duration_seconds": round(provider_route.duration_seconds, 2),
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        [round(lon, 6), round(lat, 6)]
                        for lon, lat in provider_route.coordinates
                    ],
                },
            },
            "fuel_stops": serialized_stops,
            "waypoints": serialized_waypoints,
            "fuel_accounting": {
                "starting_fuel_gallons": round(req.vehicle.starting_fuel_gallons, 4),
                "fuel_consumed_gallons": round(acc.fuel_consumed_gallons, 4),
                "en_route_gallons_purchased": round(acc.en_route_gallons_purchased, 4),
                "en_route_purchase_cost": round(acc.en_route_purchase_cost, 2),
                "ending_fuel_gallons": round(acc.ending_fuel_gallons, 4),
                "initial_tank_cost_included": False,
            },
            "geojson": geojson,
            "data_quality": {
                "station_dataset_version": fingerprint.dataset_version or "unversioned",
                "verified_station_count": spatial_index.count,
                "candidate_station_count": len(corridor_result.candidates),
                "geographic_scope": "CONUS_ONLY",
                "projected_crs": GeospatialConfig().projected_crs,
                "unresolved_stations_excluded": True,
                "detour_distances_are_estimates": True,
                "warnings": warnings,
            },
            "performance": {
                "cache_hit": False,
                "routing_api_calls": routing_calls,
                "processing_time_ms": elapsed_ms,
            },
        }

        self._cache_service.set(cache_key, response_payload)
        return response_payload
