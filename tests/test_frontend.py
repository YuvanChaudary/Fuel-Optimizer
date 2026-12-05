"""Frontend template, static asset, security, and live-server integration tests (Milestone 5)."""

from __future__ import annotations

import csv
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import django
import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.core.cache import cache
from django.core.handlers.wsgi import WSGIHandler
from django.core.servers.basehttp import WSGIServer, WSGIRequestHandler
from django.test import SimpleTestCase, override_settings

from apps.geospatial.crs import METERS_PER_MILE
from apps.geospatial.spatial_index import REQUIRED_CLEAN_STATION_COLUMNS, invalidate_station_spatial_index

LEAFLET_CSS_URL = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
LEAFLET_CSS_SRI = "sha384-sHL9NAb7lN7rfvG5lfHpm643Xkcjzp4jFvuavGOndn6pjVqS6ny56CAt3nsEVT4H"
LEAFLET_JS_URL = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"
LEAFLET_JS_SRI = "sha384-cxOPjt7s7Iz04uaHJceBmS+qpjv2JkIHNVcuOrM+YHwZOmJGBXI00mdUXEq65HTH"


def _ors_payload(coords: list[list[float]], distance_miles: float, duration_seconds: float = 10800.0) -> dict:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "summary": {
                        "distance": distance_miles * METERS_PER_MILE,
                        "duration": duration_seconds,
                    }
                },
                "geometry": {"type": "LineString", "coordinates": coords},
            }
        ],
    }


@override_settings(ORS_API_KEY="super-secret-ors-key-never-expose")
class TestFrontendAssetsAndSecurity(SimpleTestCase):
    """Verify dashboard HTML, pinned Leaflet SRI, canonical field bindings, and JS security."""

    def test_dashboard_renders_200_with_leaflet_sri_and_no_secret_exposure(self) -> None:
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")
        html = resp.content.decode("utf-8")

        self.assertIn("Spotter Fuel Optimizer", html)
        self.assertIn(LEAFLET_CSS_URL, html)
        self.assertIn(LEAFLET_CSS_SRI, html)
        self.assertIn(LEAFLET_JS_URL, html)
        self.assertIn(LEAFLET_JS_SRI, html)
        self.assertIn('crossorigin="anonymous"', html)
        self.assertIn('rel="icon"', html)
        self.assertIn("/static/css/styles.css", html)
        self.assertIn("/static/js/app.js", html)
        self.assertIn("https://tiles.stadiamaps.com/tiles/alidade_smooth/{z}/{x}/{y}{r}.png", html)
        self.assertIn("Stadia Maps", html)
        self.assertIn("OpenMapTiles", html)
        self.assertIn("OpenStreetMap", html)
        self.assertNotIn("tile.openstreetmap.org", html)

        # Secrets must never appear in rendered template.
        self.assertNotIn("super-secret-ors-key-never-expose", html)
        self.assertNotIn("ORS_API_KEY", html)

        # Canonical input IDs and accounting labels present.
        for element_id in (
            "start-lat",
            "start-lng",
            "finish-lat",
            "finish-lng",
            "vehicle-mpg",
            "tank-capacity",
            "starting-fuel",
            "corridor-miles",
            "optimize-btn",
            "acc-purchase-cost",
            "acc-gallons-purchased",
            "acc-ending-fuel",
            "warnings-list",
            "map-tile-notice",
            "map-container",
        ):
            self.assertIn(f'id="{element_id}"', html)

    @override_settings(MAP_TILE_URL="")
    def test_missing_tile_provider_configuration_renders_safely_with_attribution(self) -> None:
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertIn('data-tile-url=""', html)
        self.assertIn("OpenStreetMap", html)
        self.assertIn('id="map-tile-notice"', html)

    @override_settings(STADIA_MAPS_API_KEY="demo-public-tile-key")
    def test_optional_tile_api_key_binds_to_tile_url_without_exposing_ors_key(self) -> None:
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertIn("api_key=demo-public-tile-key", html)
        self.assertNotIn("super-secret-ors-key-never-expose", html)
        self.assertNotIn("ORS_API_KEY", html)

    def test_frontend_static_files_exist_are_safe_and_reference_canonical_fields(self) -> None:
        static_files = {
            "css": PROJECT_ROOT / "static" / "css" / "styles.css",
            "api": PROJECT_ROOT / "static" / "js" / "api.js",
            "map": PROJECT_ROOT / "static" / "js" / "map.js",
            "app": PROJECT_ROOT / "static" / "js" / "app.js",
        }
        for name, path in static_files.items():
            self.assertTrue(path.is_file(), f"Missing static file {name}: {path}")

        api_js = static_files["api"].read_text(encoding="utf-8")
        map_js = static_files["map"].read_text(encoding="utf-8")
        app_js = static_files["app"].read_text(encoding="utf-8")

        # Never use unsafe DOM injection or direct browser ORS calls.
        for js_src in (api_js, map_js, app_js):
            self.assertNotIn(".innerHTML", js_src)
            self.assertNotIn(".outerHTML", js_src)
            self.assertNotIn("document.write", js_src)
            self.assertNotIn("openrouteservice.org", js_src)
            self.assertNotIn("ORS_API_KEY", js_src)

        # Canonical response fields used by app.js and map.js.
        for field in (
            "en_route_gallons_purchased",
            "en_route_purchase_cost",
            "ending_fuel_gallons",
            "starting_fuel_gallons",
            "fuel_consumed_gallons",
            "initial_tank_cost_included",
            "routing_api_calls",
            "cache_hit",
            "verified_station_count",
            "candidate_station_count",
        ):
            self.assertIn(field, app_js)

        # Duplicate submission guard present.
        self.assertIn("isSubmitting", app_js)
        self.assertIn("optimizeBtn.disabled", app_js)
        self.assertIn("map-tile-notice", app_js)
        # Compliant Stadia Maps tile provider, attribution, and tileerror handling present in map.js.
        self.assertNotIn("tile.openstreetmap.org", map_js)
        self.assertIn("tiles.stadiamaps.com/tiles/alidade_smooth", map_js)
        self.assertIn("Stadia Maps", map_js)
        self.assertIn("OpenMapTiles", map_js)
        self.assertIn("OpenStreetMap", map_js)
        self.assertIn("tileerror", map_js)
        self.assertIn("onTileError", map_js)
        self.assertIn("attributionControl", map_js)


class _QuietWSGIHandler(WSGIRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return


@override_settings(
    ORS_API_KEY="test-live-server-ors-key",
    RATE_LIMIT_ENABLED=False,
    CLEAN_STATIONS_CSV_PATH=PROJECT_ROOT / "data" / "fuel_stations_clean.csv",
)
class TestFrontendLiveServerIntegration(SimpleTestCase):
    """End-to-end HTTP integration against the running Django WSGI + StaticFiles server."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        invalidate_station_spatial_index()
        wsgi_app = StaticFilesHandler(WSGIHandler())
        self._httpd = WSGIServer(("127.0.0.1", 0), _QuietWSGIHandler)
        self._httpd.set_app(wsgi_app)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        port = self._httpd.server_address[1]
        self.live_server_url = f"http://127.0.0.1:{port}"

    def tearDown(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5.0)
        cache.clear()
        invalidate_station_spatial_index()
        super().tearDown()

    def _mock_ors(self, handler):
        real_client_cls = httpx.Client

        def factory(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            return real_client_cls(*args, **kwargs)

        return patch("apps.routing.services.routing_provider.httpx.Client", side_effect=factory)

    def test_live_server_serves_dashboard_static_assets_and_api_states(self) -> None:
        # 1. Verify GET / and static CSS/JS assets over live HTTP.
        r_html = httpx.get(f"{self.live_server_url}/", timeout=10.0)
        self.assertEqual(r_html.status_code, 200)
        self.assertNotIn("test-live-server-ors-key", r_html.text)

        for asset_path in (
            "/static/css/styles.css",
            "/static/js/api.js",
            "/static/js/map.js",
            "/static/js/app.js",
        ):
            r_asset = httpx.get(f"{self.live_server_url}{asset_path}", timeout=10.0)
            self.assertEqual(r_asset.status_code, 200, f"Failed static asset: {asset_path}")

        # 2. Verify POST /api/v1/optimize/ with empty zero-row fixture -> HTTP 200 + empty stops + warning.
        def short_handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=_ors_payload([[-97.7431, 30.2672], [-96.7970, 32.7767]], 195.2, 10800.0),
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            empty_csv = Path(tmpdir) / "empty_clean.csv"
            with empty_csv.open("w", encoding="utf-8", newline="") as fh:
                csv.writer(fh).writerow(REQUIRED_CLEAN_STATION_COLUMNS)

            with override_settings(CLEAN_STATIONS_CSV_PATH=empty_csv), self._mock_ors(short_handler):
                invalidate_station_spatial_index()
                r_ok = httpx.post(
                    f"{self.live_server_url}/api/v1/optimize/",
                    json={
                        "start": {"lat": 30.2672, "lng": -97.7431},
                        "finish": {"lat": 32.7767, "lng": -96.7970},
                        "vehicle": {"mpg": 10, "tank_capacity_gallons": 50, "starting_fuel_gallons": 50},
                        "options": {"corridor_miles": 3},
                    },
                    timeout=10.0,
                )
        self.assertEqual(r_ok.status_code, 200)
        body_ok = r_ok.json()
        self.assertEqual(body_ok["fuel_stops"], [])
        self.assertEqual(body_ok["data_quality"]["verified_station_count"], 0)
        self.assertTrue(
            any("No verified fuel stations" in w for w in body_ok["data_quality"]["warnings"])
        )

        # 3. Verify HTTP 422 NO_FEASIBLE_FUEL_PLAN over live HTTP when refuelling is required.
        def long_handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=_ors_payload([[-97.7431, 30.2672], [-87.6298, 41.8781]], 1020.0, 54000.0),
            )

        with self._mock_ors(long_handler):
            r_422 = httpx.post(
                f"{self.live_server_url}/api/v1/optimize/",
                json={
                    "start": {"lat": 30.2672, "lng": -97.7431},
                    "finish": {"lat": 41.8781, "lng": -87.6298},
                },
                timeout=10.0,
            )
        self.assertEqual(r_422.status_code, 422)
        self.assertEqual(r_422.json()["error"]["code"], "NO_FEASIBLE_FUEL_PLAN")

        # 4. Verify HTTP 502 provider failure over live HTTP.
        def err_handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(503, json={"error": "unavailable"})

        with self._mock_ors(err_handler):
            r_502 = httpx.post(
                f"{self.live_server_url}/api/v1/optimize/",
                json={
                    "start": {"lat": 30.2672, "lng": -97.7431},
                    "finish": {"lat": 32.7767, "lng": -96.7970},
                    "options": {"corridor_miles": 4},
                },
                timeout=10.0,
            )
        self.assertEqual(r_502.status_code, 502)
        self.assertEqual(r_502.json()["error"]["code"], "ROUTING_PROVIDER_ERROR")


if __name__ == "__main__":
    unittest.main()
