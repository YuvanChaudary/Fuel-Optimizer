"""Django template view serving the Spotter Fuel Optimizer dashboard."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.views.generic import TemplateView

from apps.api.serializers import DEFAULT_CORRIDOR_MILES
from apps.routing.domain.models import (
    DEFAULT_MPG,
    DEFAULT_STARTING_FUEL_GALLONS,
    DEFAULT_TANK_CAPACITY_GALLONS,
)


class DashboardView(TemplateView):
    """Serve the route-optimization map dashboard at ``GET /``."""

    template_name = "index.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        tile_url = str(getattr(settings, "MAP_TILE_URL", "") or "").strip()
        tile_api_key = str(getattr(settings, "STADIA_MAPS_API_KEY", "") or "").strip()
        if tile_url and tile_api_key and "api_key=" not in tile_url:
            separator = "&" if "?" in tile_url else "?"
            tile_url = f"{tile_url}{separator}api_key={tile_api_key}"

        context["api_optimize_url"] = "/api/v1/optimize/"
        context["map_tile_url"] = tile_url
        context["map_tile_attribution"] = str(
            getattr(
                settings,
                "MAP_TILE_ATTRIBUTION",
                "© Stadia Maps © OpenMapTiles © OpenStreetMap contributors",
            )
            or ""
        ).strip()
        context["map_tile_max_zoom"] = 20
        context["defaults"] = {
            "mpg": DEFAULT_MPG,
            "tank_capacity_gallons": DEFAULT_TANK_CAPACITY_GALLONS,
            "starting_fuel_gallons": DEFAULT_STARTING_FUEL_GALLONS,
            "corridor_miles": DEFAULT_CORRIDOR_MILES,
        }
        return context
