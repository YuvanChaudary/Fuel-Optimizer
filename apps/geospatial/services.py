"""High-level orchestration service for Milestone 2 geospatial operations."""

from __future__ import annotations

from typing import Any

from apps.geospatial.config import GeospatialConfig
from apps.geospatial.corridor import CorridorQueryResult, query_route_corridor
from apps.geospatial.detour_estimator import RouteNode, calculate_effective_leg_distance
from apps.geospatial.spatial_index import SpatialIndexManager, StationSpatialIndex


class GeospatialService:
    """Reusable facade coordinating lazy spatial indexing and corridor queries."""

    def __init__(
        self,
        config: GeospatialConfig | None = None,
        index_manager: SpatialIndexManager | None = None,
        dataset_version: str = "",
    ) -> None:
        self._config = config or GeospatialConfig()
        self._index_manager = index_manager or SpatialIndexManager()
        self._dataset_version = dataset_version

    @property
    def config(self) -> GeospatialConfig:
        """Return immutable geospatial configuration."""
        return self._config

    def get_spatial_index(self, force_rebuild: bool = False) -> StationSpatialIndex:
        """Return lazily initialized thread-safe spatial index for configured dataset."""
        return self._index_manager.get_index(
            csv_path=self._config.clean_stations_path,
            dataset_version=self._dataset_version,
            force_rebuild=force_rebuild,
        )

    def invalidate_index(self) -> None:
        """Invalidate the cached spatial index."""
        self._index_manager.invalidate()

    def get_index_status(self) -> dict[str, Any]:
        """Return diagnostic metadata about index state without forcing a build."""
        return {
            "initialized": self._index_manager.is_initialized,
            "build_count": self._index_manager.build_count,
            "clean_stations_path": str(self._config.clean_stations_path),
            "dataset_version": self._dataset_version,
            "projected_crs": self._config.projected_crs,
        }

    def find_corridor_candidates(
        self,
        route_geometry: Any,
        corridor_miles: float | None = None,
        access_factor: float | None = None,
        egress_factor: float | None = None,
    ) -> CorridorQueryResult:
        """Filter and linear-reference stations along a route using configured defaults."""
        spatial_index = self.get_spatial_index()
        return query_route_corridor(
            route_geometry=route_geometry,
            spatial_index=spatial_index,
            corridor_miles=(
                self._config.corridor_miles if corridor_miles is None else corridor_miles
            ),
            access_factor=(
                self._config.access_factor if access_factor is None else access_factor
            ),
            egress_factor=(
                self._config.egress_factor if egress_factor is None else egress_factor
            ),
        )

    @staticmethod
    def calculate_leg_miles(current_node: RouteNode, next_node: RouteNode) -> float:
        """Calculate effective leg miles between two forward route nodes."""
        return calculate_effective_leg_distance(current_node=current_node, next_node=next_node)
