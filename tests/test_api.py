"""Comprehensive API tests for ``POST /api/v1/optimize/`` (Milestone 4)."""

from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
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

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient

from apps.geospatial.crs import METERS_PER_MILE, project_from_conus, project_to_conus
from apps.geospatial.spatial_index import (
    REQUIRED_CLEAN_STATION_COLUMNS,
    SpatialIndexManager,
    invalidate_station_spatial_index,
)
from apps.routing.services.routing_provider import OpenRouteServiceClient

# Standard CONUS test endpoints (request inputs only; never stored in production data).
AUSTIN = {"lat": 30.2672, "lng": -97.7431}
DALLAS = {"lat": 32.7767, "lng": -96.7970}
CHICAGO = {"lat": 41.8781, "lng": -87.6298}

# Official HeiGIT OpenRouteService endpoint (controlled test input; independent of local .env).
OFFICIAL_ORS_BASE_URL = "https://api.heigit.org/openrouteservice"
LEGACY_ORS_BASE_URL = "https://api.openrouteservice.org"

SHORT_ROUTE_COORDS = [
    [-97.7431, 30.2672],
    [-97.1467, 31.5493],
    [-96.7970, 32.7767],
]

LONG_ROUTE_COORDS = [
    [-97.7431, 30.2672],
    [-96.7970, 32.7767],
    [-94.5786, 39.0997],
    [-90.1994, 38.6270],
    [-87.6298, 41.8781],
]


def _make_ors_payload(
    coords: list[list[float]],
    distance_miles: float,
    duration_seconds: float = 10800.0,
) -> dict:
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
                "geometry": {
                    "type": "LineString",
                    "coordinates": coords,
                },
            }
        ],
    }


def _write_synthetic_stations_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(REQUIRED_CLEAN_STATION_COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _synthetic_station_row(
    station_id: str,
    name: str,
    lon: float,
    lat: float,
    price: float,
    city: str = "Midway",
    state: str = "MO",
) -> dict[str, str]:
    return {
        "OPIS Truckstop ID": station_id,
        "Truckstop Name": name,
        "Address": "100 Highway Blvd",
        "City": city,
        "State": state,
        "Rack ID": "42",
        "Retail Price": f"{price:.4f}",
        "Latitude": f"{lat:.6f}",
        "Longitude": f"{lon:.6f}",
        "Geocode_Source": "synthetic_test_fixture",
        "Geocode_Precision": "synthetic",
        "Geocode_Confidence": "1.0",
        "Geocode_Notes": "Synthetic Milestone 4 API fixture",
    }


class TestRoutingProviderClient(unittest.TestCase):
    """Tests for OpenRouteService HTTP client, timeouts, errors, and unit conversions."""

    def test_successful_ors_request_headers_and_unit_conversion(self) -> None:
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(
                200,
                json=_make_ors_payload(SHORT_ROUTE_COORDS, distance_miles=195.5, duration_seconds=10420.0),
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            client = OpenRouteServiceClient(
                api_key="secret-test-key",
                base_url=OFFICIAL_ORS_BASE_URL,
                profile="driving-hgv",
                http_client=http_client,
            )
            from apps.geospatial.crs import validate_conus_coordinate

            res = client.get_directions(
                validate_conus_coordinate(AUSTIN["lng"], AUSTIN["lat"]),
                validate_conus_coordinate(DALLAS["lng"], DALLAS["lat"]),
            )

        self.assertEqual(len(captured), 1)
        req = captured[0]
        self.assertEqual(
            str(req.url),
            "https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson",
        )
        self.assertEqual(req.headers.get("Authorization"), "secret-test-key")
        self.assertNotIn("secret-test-key", str(req.url))
        self.assertAlmostEqual(res.distance_miles, 195.5, places=6)
        self.assertEqual(res.duration_seconds, 10420.0)
        self.assertEqual(len(res.coordinates), 3)


@override_settings(
    ORS_API_KEY="test-ors-api-key",
    ORS_BASE_URL=OFFICIAL_ORS_BASE_URL,
    RATE_LIMIT_ENABLED=False,
    CLEAN_STATIONS_CSV_PATH=PROJECT_ROOT / "data" / "fuel_stations_clean.csv",
)
class TestOptimizeEndpointAPI(SimpleTestCase):
    """Integrated DRF APIClient tests for ``POST /api/v1/optimize/``."""

    def setUp(self) -> None:
        cache.clear()
        invalidate_station_spatial_index()
        self.client = APIClient()
        self.url = "/api/v1/optimize/"

    def tearDown(self) -> None:
        cache.clear()
        invalidate_station_spatial_index()

    def _mock_httpx_transport(self, handler):
        real_client_cls = httpx.Client

        def factory(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            return real_client_cls(*args, **kwargs)

        return patch("apps.routing.services.routing_provider.httpx.Client", side_effect=factory)

    # ------------------------------------------------------------------
    # Request validation & CONUS geographic scope
    # ------------------------------------------------------------------

    def test_missing_or_malformed_inputs_return_400_with_zero_routing_calls(self) -> None:
        call_count = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            return httpx.Response(200, json=_make_ors_payload(SHORT_ROUTE_COORDS, 195.0))

        invalid_payloads = [
            {"finish": DALLAS},  # missing start
            {"start": AUSTIN},  # missing finish
            {"start": {"lat": 95.0, "lng": -97.0}, "finish": DALLAS},  # invalid latitude
            {"start": {"lat": -90.1, "lng": -97.0}, "finish": DALLAS},  # invalid latitude
            {"start": {"lat": 30.0, "lng": 181.0}, "finish": DALLAS},  # invalid longitude
            {"start": {"lat": 30.0, "lng": -181.0}, "finish": DALLAS},  # invalid longitude
            {"start": {"lat": "30.2", "lng": -97.7}, "finish": DALLAS},  # non-numeric lat
            {"start": {"lat": True, "lng": -97.7}, "finish": DALLAS},  # bool rejected
            {"start": {"lat": 30.2, "lng": -97.7, "extra": 1}, "finish": DALLAS},  # unknown key
            {"start": [30.2672, -97.7431], "finish": DALLAS},  # [lat, lng] swapped order -> invalid lat
            {"start": [-97.7431], "finish": DALLAS},  # malformed GeoJSON array
            {"start": AUSTIN, "finish": DALLAS, "vehicle": {"mpg": 0}},  # invalid mpg
            {"start": AUSTIN, "finish": DALLAS, "vehicle": {"mpg": -10}},  # negative mpg
            {"start": AUSTIN, "finish": DALLAS, "vehicle": {"tank_capacity_gallons": 0}},
            {"start": AUSTIN, "finish": DALLAS, "vehicle": {"starting_fuel_gallons": -1}},
            {"start": AUSTIN, "finish": DALLAS, "vehicle": {"tank_capacity_gallons": 40, "starting_fuel_gallons": 45}},
            {"start": AUSTIN, "finish": DALLAS, "options": {"corridor_miles": 0}},
            {"start": AUSTIN, "finish": DALLAS, "options": {"corridor_miles": -3}},
            {"start": AUSTIN, "finish": DALLAS, "options": {"unsupported_flag": True}},
            {"start": AUSTIN, "finish": DALLAS, "unknown_top": 123},
            {"start": AUSTIN, "finish": dict(AUSTIN)},  # identical endpoints
        ]

        with self._mock_httpx_transport(handler):
            for payload in invalid_payloads:
                resp = self.client.post(self.url, data=payload, format="json")
                self.assertEqual(resp.status_code, 400, f"Payload {payload!r} returned {resp.status_code}")
                data = resp.json()
                self.assertIn("error", data)
                self.assertIn("code", data["error"])
                self.assertIn("message", data["error"])

            # Non-finite JSON token test ("NaN" / "Infinity" strings in raw JSON body).
            for raw_json in (
                '{"start":{"lat":NaN,"lng":-97.0},"finish":{"lat":32.7,"lng":-96.8}}',
                '{"start":{"lat":30.2,"lng":Infinity},"finish":{"lat":32.7,"lng":-96.8}}',
                '{"not valid json',
            ):
                resp = self.client.post(self.url, data=raw_json, content_type="application/json")
                self.assertEqual(resp.status_code, 400)

        self.assertEqual(call_count, 0)

    def test_non_conus_endpoints_return_422_with_zero_routing_calls(self) -> None:
        call_count = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            return httpx.Response(200, json=_make_ors_payload(SHORT_ROUTE_COORDS, 195.0))

        non_conus_cases = [
            {"start": {"lat": 61.2181, "lng": -149.9003}, "finish": DALLAS},  # Anchorage, AK
            {"start": AUSTIN, "finish": {"lat": 21.3069, "lng": -157.8583}},  # Honolulu, HI
            {"start": AUSTIN, "finish": {"lat": 18.4655, "lng": -66.1057}},  # San Juan, PR
            {"start": {"lat": 51.5074, "lng": -0.1278}, "finish": DALLAS},  # London, UK
        ]
        with self._mock_httpx_transport(handler):
            for payload in non_conus_cases:
                resp = self.client.post(self.url, data=payload, format="json")
                self.assertEqual(resp.status_code, 422)
                self.assertEqual(resp.json()["error"]["code"], "UNSUPPORTED_REGION")

        self.assertEqual(call_count, 0)

    # ------------------------------------------------------------------
    # Routing provider errors & secrets safety
    # ------------------------------------------------------------------

    def test_provider_timeout_504_rate_limit_429_and_error_502(self) -> None:
        timeout_calls = 0

        def timeout_handler(request: httpx.Request) -> httpx.Response:
            nonlocal timeout_calls
            timeout_calls += 1
            raise httpx.ReadTimeout("Timed out", request=request)

        with self._mock_httpx_transport(timeout_handler):
            resp1 = self.client.post(self.url, data={"start": AUSTIN, "finish": DALLAS}, format="json")
            resp2 = self.client.post(self.url, data={"start": AUSTIN, "finish": DALLAS}, format="json")
            self.assertEqual(resp1.status_code, 504)
            self.assertEqual(resp2.status_code, 504)
            self.assertEqual(resp1.json()["error"]["code"], "ROUTING_PROVIDER_TIMEOUT")
        self.assertEqual(timeout_calls, 2)

        def rate_limit_handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, json={"error": "Too many requests"})

        with self._mock_httpx_transport(rate_limit_handler):
            resp = self.client.post(self.url, data={"start": AUSTIN, "finish": DALLAS}, format="json")
            self.assertEqual(resp.status_code, 429)
            self.assertEqual(resp.json()["error"]["code"], "RATE_LIMIT_EXCEEDED")

        # Repeated identical 502 request must invoke provider each time (not cached).
        error_502_calls = 0

        def repeated_502_handler(_request: httpx.Request) -> httpx.Response:
            nonlocal error_502_calls
            error_502_calls += 1
            return httpx.Response(500, json={"error": "upstream crash"})

        with self._mock_httpx_transport(repeated_502_handler):
            r_err1 = self.client.post(self.url, data={"start": AUSTIN, "finish": DALLAS}, format="json")
            r_err2 = self.client.post(self.url, data={"start": AUSTIN, "finish": DALLAS}, format="json")
            self.assertEqual(r_err1.status_code, 502)
            self.assertEqual(r_err2.status_code, 502)
            self.assertEqual(r_err1.json()["error"]["code"], "ROUTING_PROVIDER_ERROR")
        self.assertEqual(error_502_calls, 2)

        for upstream_body, upstream_status in [
            ({"error": "upstream crash"}, 500),
            ({"error": "bad request"}, 400),
            ({"features": []}, 200),  # malformed missing features
            ({"features": [{"geometry": {"type": "Point", "coordinates": [-97, 30]}, "properties": {"summary": {"distance": 1000, "duration": 10}}}]}, 200),
            ({"features": [{"geometry": {"type": "LineString", "coordinates": [[-97, 30], [-96, 32]]}, "properties": {}}]}, 200),
        ]:
            def err_handler(_request: httpx.Request, b=upstream_body, s=upstream_status) -> httpx.Response:
                return httpx.Response(s, json=b)

            with self._mock_httpx_transport(err_handler):
                resp = self.client.post(self.url, data={"start": AUSTIN, "finish": DALLAS}, format="json")
                self.assertEqual(resp.status_code, 502)
                self.assertEqual(resp.json()["error"]["code"], "ROUTING_PROVIDER_ERROR")

    @override_settings(ORS_API_KEY="")
    def test_missing_api_key_returns_safe_config_error_without_exposing_env(self) -> None:
        resp = self.client.post(self.url, data={"start": AUSTIN, "finish": DALLAS}, format="json")
        self.assertEqual(resp.status_code, 500)
        body = resp.json()
        self.assertEqual(body["error"]["code"], "ROUTING_CONFIGURATION_ERROR")
        serialized = json.dumps(body)
        self.assertNotIn("ORS_API_KEY", serialized)
        self.assertNotIn("Traceback", serialized)

    def test_unexpected_internal_error_returns_safe_500_without_traceback(self) -> None:
        def ok_handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_make_ors_payload(SHORT_ROUTE_COORDS, 195.0))

        with self._mock_httpx_transport(ok_handler), patch(
            "apps.routing.services.optimize_service.optimize_fuel_plan",
            side_effect=RuntimeError("sensitive C:\\internal\\path secret-key"),
        ):
            resp = self.client.post(self.url, data={"start": AUSTIN, "finish": DALLAS}, format="json")

        self.assertEqual(resp.status_code, 500)
        body = resp.json()
        self.assertEqual(body["error"]["code"], "INTERNAL_SERVER_ERROR")
        serialized = json.dumps(body)
        self.assertNotIn("C:\\internal\\path", serialized)
        self.assertNotIn("secret-key", serialized)
        self.assertNotIn("Traceback", serialized)

    # ------------------------------------------------------------------
    # Empty production dataset behavior (Correction 4 Case A & Case B)
    # ------------------------------------------------------------------

    def test_empty_production_dataset_reachable_returns_200_and_canonical_contract(self) -> None:
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json=_make_ors_payload(SHORT_ROUTE_COORDS, 195.2, 10800.0))

        with tempfile.TemporaryDirectory() as tmpdir:
            empty_csv = Path(tmpdir) / "empty_clean.csv"
            with empty_csv.open("w", encoding="utf-8", newline="") as fh:
                csv.writer(fh).writerow(REQUIRED_CLEAN_STATION_COLUMNS)

            with override_settings(CLEAN_STATIONS_CSV_PATH=empty_csv), self._mock_httpx_transport(handler):
                invalidate_station_spatial_index()
                resp = self.client.post(
                    self.url,
                    data={"start": [AUSTIN["lng"], AUSTIN["lat"]], "finish": [DALLAS["lng"], DALLAS["lat"]]},
                    format="json",
                )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(calls, 1)
        data = resp.json()

        # Verify exact canonical top-level keys.
        self.assertEqual(
            set(data.keys()),
            {"route", "fuel_stops", "waypoints", "fuel_accounting", "geojson", "data_quality", "performance"},
        )
        # Verify canonical route keys.
        self.assertEqual(set(data["route"].keys()), {"distance_miles", "duration_seconds", "geometry"})
        self.assertEqual(data["route"]["geometry"]["type"], "LineString")
        self.assertAlmostEqual(data["route"]["distance_miles"], 195.2, places=3)

        # Verify empty production index response details (no fabricated stops).
        self.assertEqual(data["fuel_stops"], [])
        self.assertEqual([w["node_type"] for w in data["waypoints"]], ["start", "finish"])
        self.assertEqual(data["data_quality"]["verified_station_count"], 0)
        self.assertEqual(data["data_quality"]["candidate_station_count"], 0)
        self.assertTrue(
            any("No verified fuel stations are currently available" in w for w in data["data_quality"]["warnings"])
        )

        # Verify canonical fuel_accounting keys and forbidden aliases absence.
        fa = data["fuel_accounting"]
        self.assertEqual(
            set(fa.keys()),
            {
                "starting_fuel_gallons",
                "fuel_consumed_gallons",
                "en_route_gallons_purchased",
                "en_route_purchase_cost",
                "ending_fuel_gallons",
                "initial_tank_cost_included",
            },
        )
        self.assertIs(fa["initial_tank_cost_included"], False)
        self.assertEqual(fa["en_route_gallons_purchased"], 0.0)
        self.assertEqual(fa["en_route_purchase_cost"], 0.0)
        self.assertGreater(fa["ending_fuel_gallons"], 0.0)
        self.assertNotIn("fuel_purchased_gallons", fa)
        self.assertNotIn("purchase_cost", fa)

        # Verify canonical performance keys and absence of routing_provider_calls.
        perf = data["performance"]
        self.assertEqual(set(perf.keys()), {"cache_hit", "routing_api_calls", "processing_time_ms"})
        self.assertIs(perf["cache_hit"], False)
        self.assertEqual(perf["routing_api_calls"], 1)
        self.assertNotIn("routing_provider_calls", perf)

        # Verify valid GeoJSON FeatureCollection containing route, start, finish only.
        self.assertEqual(data["geojson"]["type"], "FeatureCollection")
        roles = [f["properties"]["role"] for f in data["geojson"]["features"]]
        self.assertEqual(roles, ["route", "start", "finish"])

    def test_empty_production_dataset_unreachable_returns_422_no_feasible_fuel_plan(self) -> None:
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json=_make_ors_payload(LONG_ROUTE_COORDS, 1020.0, 54000.0))

        with tempfile.TemporaryDirectory() as tmpdir:
            empty_csv = Path(tmpdir) / "empty_clean.csv"
            with empty_csv.open("w", encoding="utf-8", newline="") as fh:
                csv.writer(fh).writerow(REQUIRED_CLEAN_STATION_COLUMNS)

            with override_settings(CLEAN_STATIONS_CSV_PATH=empty_csv), self._mock_httpx_transport(handler):
                invalidate_station_spatial_index()
                resp = self.client.post(self.url, data={"start": AUSTIN, "finish": CHICAGO}, format="json")
                self.assertEqual(resp.status_code, 422)
                body = resp.json()
                self.assertEqual(body["error"]["code"], "NO_FEASIBLE_FUEL_PLAN")
                self.assertIn("0 verified stations", body["error"]["message"])

                # Verify infeasible response is NOT cached (second call invokes routing provider again).
                resp2 = self.client.post(self.url, data={"start": AUSTIN, "finish": CHICAGO}, format="json")
                self.assertEqual(resp2.status_code, 422)

            self.assertEqual(calls, 2)

            # Also prove effective-distance decision uses starting fuel / vehicle capacity rather than naive 500 mi check:
            def short_handler(_request: httpx.Request) -> httpx.Response:
                return httpx.Response(200, json=_make_ors_payload(SHORT_ROUTE_COORDS, 195.0, 10800.0))

            with override_settings(CLEAN_STATIONS_CSV_PATH=empty_csv), self._mock_httpx_transport(short_handler):
                resp_low_fuel = self.client.post(
                    self.url,
                    data={
                        "start": AUSTIN,
                        "finish": DALLAS,
                        "vehicle": {"mpg": 10.0, "tank_capacity_gallons": 50.0, "starting_fuel_gallons": 10.0},
                    },
                    format="json",
                )
        self.assertEqual(resp_low_fuel.status_code, 422)
        self.assertEqual(resp_low_fuel.json()["error"]["code"], "NO_FEASIBLE_FUEL_PLAN")

    # ------------------------------------------------------------------
    # Cache hits/misses & dataset fingerprint invalidation
    # ------------------------------------------------------------------

    def test_cache_miss_then_hit_and_parameter_invalidation(self) -> None:
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json=_make_ors_payload(SHORT_ROUTE_COORDS, 195.2, 10800.0))

        payload = {"start": AUSTIN, "finish": DALLAS}
        with self._mock_httpx_transport(handler):
            r1 = self.client.post(self.url, data=payload, format="json")
            self.assertEqual(r1.status_code, 200)
            self.assertIs(r1.json()["performance"]["cache_hit"], False)
            self.assertEqual(r1.json()["performance"]["routing_api_calls"], 1)
            self.assertEqual(calls, 1)

            # Identical request hits cache -> 0 provider calls!
            r2 = self.client.post(self.url, data=payload, format="json")
            self.assertEqual(r2.status_code, 200)
            self.assertIs(r2.json()["performance"]["cache_hit"], True)
            self.assertEqual(r2.json()["performance"]["routing_api_calls"], 0)
            self.assertEqual(calls, 1)

            # Changing vehicle / corridor invalidates key -> cache miss -> 1 new call.
            r3 = self.client.post(
                self.url,
                data={"start": AUSTIN, "finish": DALLAS, "options": {"corridor_miles": 5.0}},
                format="json",
            )
            self.assertEqual(r3.status_code, 200)
            self.assertIs(r3.json()["performance"]["cache_hit"], False)
            self.assertEqual(r3.json()["performance"]["routing_api_calls"], 1)
            self.assertEqual(calls, 2)

            # Changing STATION_DATASET_VERSION invalidates cache.
            with override_settings(STATION_DATASET_VERSION="v2-updated"):
                r4 = self.client.post(self.url, data=payload, format="json")
                self.assertEqual(r4.status_code, 200)
                self.assertIs(r4.json()["performance"]["cache_hit"], False)
                self.assertEqual(calls, 3)

    def test_cache_key_full_coordinate_precision_neg_zero_and_provider_url_normalization(self) -> None:
        from apps.geospatial.crs import WGS84Coordinate
        from apps.geospatial.spatial_index import DatasetFingerprint
        from apps.routing.domain.models import VehicleConfig
        from apps.routing.services.cache_service import build_optimization_cache_key

        fp = DatasetFingerprint(
            dataset_path="data/fuel_stations_clean.csv",
            mtime_ns=12345,
            size_bytes=158,
            dataset_version="v1",
            projected_crs="EPSG:5070",
        )
        veh_a = VehicleConfig(mpg=10, tank_capacity_gallons=50, starting_fuel_gallons=50)
        veh_b = VehicleConfig(mpg=10.0, tank_capacity_gallons=50.0, starting_fuel_gallons=50.0)

        # 0. Intended default endpoint is the official HeiGIT URL, and the settings-derived
        #    key (class-level controlled override) equals the explicit official-URL key.
        import config.settings as project_settings

        self.assertEqual(project_settings.DEFAULT_ORS_BASE_URL, OFFICIAL_ORS_BASE_URL)
        k_settings_default = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
        )
        k_explicit_default = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
            routing_base_url=OFFICIAL_ORS_BASE_URL,
        )
        self.assertEqual(k_settings_default, k_explicit_default)

        # 1. Sub-six-decimal coordinate differences must produce distinct keys.
        k_sub1 = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672001),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
        )
        k_sub2 = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672002),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
        )
        self.assertNotEqual(k_sub1, k_sub2)

        # 2. Equivalent numeric inputs & -0.0 normalization must produce identical keys.
        k_neg_zero = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-0.0, latitude=-0.0),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3,
            dataset_fingerprint=fp,
        )
        k_pos_zero = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=0.0, latitude=0.0),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_b,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
        )
        self.assertEqual(k_neg_zero, k_pos_zero)

        # 3. Equivalent normalized base URLs produce identical keys; different hosts/paths differ.
        k_url_canon = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
            routing_base_url=OFFICIAL_ORS_BASE_URL,
        )
        k_url_variant = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
            routing_base_url="  HTTPS://API.HeiGIT.ORG/openrouteservice///  ",
        )
        k_url_other_host = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
            routing_base_url="https://routing.example.com",
        )
        k_url_other_path = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
            routing_base_url="https://api.heigit.org/openrouteservice/custom",
        )
        k_url_legacy = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
            routing_base_url=LEGACY_ORS_BASE_URL,
        )
        self.assertEqual(k_url_canon, k_url_variant)
        self.assertEqual(k_url_canon, k_settings_default)
        self.assertNotEqual(k_url_canon, k_url_other_host)
        self.assertNotEqual(k_url_canon, k_url_other_path)
        self.assertNotEqual(k_url_canon, k_url_legacy)

        # 3b. Hostname/scheme normalization vs path-case & userinfo/port/query preservation.
        k_case_path_upper = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
            routing_base_url="  HTTPS://UserA:SecretPass@API.Example.COM:8443/V2/Proxy///?Tenant=1 ",
        )
        k_case_path_equiv = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
            routing_base_url="https://UserA:SecretPass@api.example.com:8443/V2/Proxy?Tenant=1",
        )
        k_case_path_lower = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
            routing_base_url="https://UserA:SecretPass@api.example.com:8443/v2/proxy?Tenant=1",
        )
        k_userinfo_lower = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
            routing_base_url="https://usera:secretpass@api.example.com:8443/V2/Proxy?Tenant=1",
        )
        self.assertEqual(k_case_path_upper, k_case_path_equiv)
        self.assertNotEqual(k_case_path_upper, k_case_path_lower)
        self.assertNotEqual(k_case_path_upper, k_userinfo_lower)

        # 4. Algorithm version & routing profile invalidation.
        k_algo2 = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
            algorithm_version="greedy-v2",
        )
        k_prof2 = build_optimization_cache_key(
            start=WGS84Coordinate(longitude=-97.7431, latitude=30.2672),
            finish=WGS84Coordinate(longitude=-96.7970, latitude=32.7767),
            vehicle=veh_a,
            corridor_miles=3.0,
            dataset_fingerprint=fp,
            routing_profile="driving-hgv",
        )
        self.assertNotEqual(k_url_canon, k_algo2)
        self.assertNotEqual(k_url_canon, k_prof2)

        # 5. End-to-end HTTP verification: sub-6-decimal distinctness + URL normalization + host change.
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json=_make_ors_payload(SHORT_ROUTE_COORDS, 195.2, 10800.0))

        with self._mock_httpx_transport(handler):
            r_a = self.client.post(
                self.url,
                data={"start": {"lat": 30.2672001, "lng": -97.7431}, "finish": DALLAS},
                format="json",
            )
            r_b = self.client.post(
                self.url,
                data={"start": {"lat": 30.2672002, "lng": -97.7431}, "finish": DALLAS},
                format="json",
            )
            self.assertEqual(r_a.status_code, 200)
            self.assertEqual(r_b.status_code, 200)
            self.assertIs(r_a.json()["performance"]["cache_hit"], False)
            self.assertIs(r_b.json()["performance"]["cache_hit"], False)
            self.assertEqual(calls, 2)

            # Equivalent normalized base URL hits cache (0 new calls).
            with override_settings(ORS_BASE_URL="  HTTPS://API.HeiGIT.ORG/openrouteservice///  "):
                r_norm = self.client.post(
                    self.url,
                    data={"start": {"lat": 30.2672001, "lng": -97.7431}, "finish": DALLAS},
                    format="json",
                )
                self.assertEqual(r_norm.status_code, 200)
                self.assertIs(r_norm.json()["performance"]["cache_hit"], True)
                self.assertEqual(r_norm.json()["performance"]["routing_api_calls"], 0)
                self.assertEqual(calls, 2)

            # Different provider host invalidates cache (1 new call).
            with override_settings(ORS_BASE_URL="https://routing.example.com"):
                r_diff_host = self.client.post(
                    self.url,
                    data={"start": {"lat": 30.2672001, "lng": -97.7431}, "finish": DALLAS},
                    format="json",
                )
                self.assertEqual(r_diff_host.status_code, 200)
                self.assertIs(r_diff_host.json()["performance"]["cache_hit"], False)
                self.assertEqual(r_diff_host.json()["performance"]["routing_api_calls"], 1)
                self.assertEqual(calls, 3)

            # Legacy (removed) endpoint is a distinct provider identity (1 new call).
            with override_settings(ORS_BASE_URL=LEGACY_ORS_BASE_URL):
                r_legacy = self.client.post(
                    self.url,
                    data={"start": {"lat": 30.2672001, "lng": -97.7431}, "finish": DALLAS},
                    format="json",
                )
                self.assertEqual(r_legacy.status_code, 200)
                self.assertIs(r_legacy.json()["performance"]["cache_hit"], False)
                self.assertEqual(r_legacy.json()["performance"]["routing_api_calls"], 1)
                self.assertEqual(calls, 4)

    # ------------------------------------------------------------------
    # Populated synthetic station fixture integration & spatial index reuse
    # ------------------------------------------------------------------

    def test_synthetic_corridor_optimization_and_index_reuse(self) -> None:
        # Build straight ~993 mi corridor in EPSG:5070 with synthetic stations (in temp file only):
        # - S1 inside corridor (~1.0 mi off route, expensive $4.10) near mile 400
        # - S2 inside corridor (~1.0 mi off route, cheap $2.70) near mile 550
        # - S_OUT outside 3.0-mile corridor (~10 mi off route, super cheap $1.50)
        p_austin = project_to_conus(AUSTIN["lng"], AUSTIN["lat"])
        p_chicago = project_to_conus(CHICAGO["lng"], CHICAGO["lat"])
        dx = p_chicago.x_meters - p_austin.x_meters
        dy = p_chicago.y_meters - p_austin.y_meters
        length_m = (dx ** 2 + dy ** 2) ** 0.5
        ux, uy = dx / length_m, dy / length_m
        px, py = -uy, ux  # perpendicular unit vector

        s1_pos = project_from_conus(p_austin.x_meters + ux * (400 * METERS_PER_MILE) + px * (1.0 * METERS_PER_MILE), p_austin.y_meters + uy * (400 * METERS_PER_MILE) + py * (1.0 * METERS_PER_MILE))
        s2_pos = project_from_conus(p_austin.x_meters + ux * (550 * METERS_PER_MILE) + px * (1.0 * METERS_PER_MILE), p_austin.y_meters + uy * (550 * METERS_PER_MILE) + py * (1.0 * METERS_PER_MILE))
        s3_pos = project_from_conus(p_austin.x_meters + ux * (800 * METERS_PER_MILE) + px * (1.0 * METERS_PER_MILE), p_austin.y_meters + uy * (800 * METERS_PER_MILE) + py * (1.0 * METERS_PER_MILE))
        sout_pos = project_from_conus(p_austin.x_meters + ux * (300 * METERS_PER_MILE) + px * (10.0 * METERS_PER_MILE), p_austin.y_meters + uy * (300 * METERS_PER_MILE) + py * (10.0 * METERS_PER_MILE))

        route_coords = [
            [AUSTIN["lng"], AUSTIN["lat"]],
            [CHICAGO["lng"], CHICAGO["lat"]],
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "synthetic_clean.csv"
            _write_synthetic_stations_csv(
                csv_path,
                [
                    _synthetic_station_row("ST_1", "Expensive Exit 400", s1_pos.longitude, s1_pos.latitude, 4.10),
                    _synthetic_station_row("ST_2", "Cheaper Exit 550", s2_pos.longitude, s2_pos.latitude, 2.70),
                    _synthetic_station_row("ST_3", "Highway Stop 800", s3_pos.longitude, s3_pos.latitude, 3.30),
                    _synthetic_station_row("ST_OUT", "Outside Corridor", sout_pos.longitude, sout_pos.latitude, 1.50),
                ],
            )

            def handler(_request: httpx.Request) -> httpx.Response:
                return httpx.Response(200, json=_make_ors_payload(route_coords, length_m / METERS_PER_MILE, 50000.0))

            with override_settings(CLEAN_STATIONS_CSV_PATH=csv_path, STATION_DATASET_VERSION="syn-v1"), self._mock_httpx_transport(handler):
                from apps.geospatial import spatial_index as si_mod

                before_builds = si_mod._DEFAULT_INDEX_MANAGER.build_count
                r1 = self.client.post(
                    self.url,
                    data={"start": AUSTIN, "finish": CHICAGO, "options": {"corridor_miles": 3.0}},
                    format="json",
                )
                r2 = self.client.post(
                    self.url,
                    data={"start": AUSTIN, "finish": CHICAGO, "options": {"corridor_miles": 3.5}},
                    format="json",
                )
                after_builds = si_mod._DEFAULT_INDEX_MANAGER.build_count

                # Modifying underlying CSV invalidates both spatial index and response cache automatically.
                _write_synthetic_stations_csv(
                    csv_path,
                    [
                        _synthetic_station_row("ST_1", "Expensive Exit 400", s1_pos.longitude, s1_pos.latitude, 4.10),
                        _synthetic_station_row("ST_2", "Cheaper Exit 550", s2_pos.longitude, s2_pos.latitude, 2.55),
                        _synthetic_station_row("ST_3", "Highway Stop 800", s3_pos.longitude, s3_pos.latitude, 3.30),
                    ],
                )
                r_after_file_change = self.client.post(
                    self.url,
                    data={"start": AUSTIN, "finish": CHICAGO, "options": {"corridor_miles": 3.0}},
                    format="json",
                )

            # Index built ONLY once across both requests even with different corridor widths!
            self.assertEqual(after_builds - before_builds, 1)
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)

            data = r1.json()
            self.assertEqual(data["data_quality"]["verified_station_count"], 4)
            self.assertEqual(data["data_quality"]["candidate_station_count"], 3)  # ST_OUT excluded
            stop_ids = [s["station_id"] for s in data["fuel_stops"]]
            self.assertNotIn("ST_OUT", stop_ids)
            self.assertEqual(stop_ids, ["ST_1", "ST_2"])

            for stop in data["fuel_stops"]:
                self.assertGreater(stop["purchase_gallons"], 0.0)
                self.assertLessEqual(stop["fuel_after_purchase_gallons"], 50.0)

            fa = data["fuel_accounting"]
            self.assertIs(fa["initial_tank_cost_included"], False)
            self.assertGreaterEqual(fa["ending_fuel_gallons"], 0.0)
            self.assertGreater(fa["en_route_gallons_purchased"], 0.0)
            self.assertGreater(fa["en_route_purchase_cost"], 0.0)

            # GeoJSON includes route, start, finish, and positive fuel stops only.
            roles = [f["properties"]["role"] for f in data["geojson"]["features"]]
            self.assertEqual(roles, ["route", "start", "finish", "fuel_stop", "fuel_stop"])

            self.assertEqual(r_after_file_change.status_code, 200)
            self.assertIs(r_after_file_change.json()["performance"]["cache_hit"], False)
            self.assertEqual(r_after_file_change.json()["performance"]["routing_api_calls"], 1)

    def test_zero_purchase_waypoint_preserved_in_waypoints_only(self) -> None:
        from apps.routing.domain.models import (
            FinishNode,
            FuelAccounting,
            FuelStation,
            FuelStop,
            OptimizationResult,
            PlanningWaypoint,
            VehicleConfig,
        )

        veh = VehicleConfig()
        fake_res = OptimizationResult(
            fuel_stops=(
                FuelStop("ST_2", "Stop 2", "Mid", "MO", 550.0, 1.0, 1.0, 2.70, 25.0, 67.50, 20.0, 45.0, 35.0, -93.0),
            ),
            waypoints=(
                PlanningWaypoint("start", "start", 0.0, 0.0, 0.0, 0.0, 0.0, 50.0, 0.0, 50.0, None, 0.0, "start"),
                PlanningWaypoint("ST_1", "station", 300.0, 1.0, 1.0, 301.0, 301.0, 19.9, 0.0, 19.9, 3.80, 0.0, "rule_2_cheaper_in_range"),
                PlanningWaypoint("ST_2", "station", 550.0, 1.0, 1.0, 252.0, 553.0, 20.0, 25.0, 45.0, 2.70, 67.50, "rule_3_partial_refuel_to_cheaper"),
                PlanningWaypoint("finish", "finish", 700.0, 0.0, 0.0, 147.0, 700.0, 5.0, 0.0, 5.0, None, 0.0, "terminal_finish"),
            ),
            fuel_accounting=FuelAccounting(
                fuel_consumed_gallons=70.0,
                en_route_gallons_purchased=25.0,
                en_route_purchase_cost=67.50,
                ending_fuel_gallons=5.0,
                initial_tank_cost_included=False,
                total_effective_distance_miles=700.0,
            ),
            total_effective_distance_miles=700.0,
            finish_route_miles=700.0,
            vehicle=veh,
        )

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_make_ors_payload(LONG_ROUTE_COORDS, 700.0))

        with self._mock_httpx_transport(handler), patch(
            "apps.routing.services.optimize_service.optimize_fuel_plan",
            return_value=fake_res,
        ):
            resp = self.client.post(self.url, data={"start": AUSTIN, "finish": CHICAGO}, format="json")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual([s["station_id"] for s in data["fuel_stops"]], ["ST_2"])
        self.assertEqual([w["node_id"] for w in data["waypoints"]], ["start", "ST_1", "ST_2", "finish"])
        st1_wp = next(w for w in data["waypoints"] if w["node_id"] == "ST_1")
        self.assertFalse(st1_wp["is_fuel_stop"])
        self.assertEqual(st1_wp["purchase_gallons"], 0.0)

    # ------------------------------------------------------------------
    # Throttle / Rate-limit verification
    # ------------------------------------------------------------------

    @override_settings(
        ORS_API_KEY="test-ors-api-key",
        RATE_LIMIT_ENABLED=True,
        API_RATE_THROTTLE_RATE="2/minute",
    )
    def test_application_rate_limit_returns_429(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_make_ors_payload(SHORT_ROUTE_COORDS, 195.0))

        # Re-read throttle rate settings on fresh AnonRateThrottle instance.
        with patch("rest_framework.throttling.AnonRateThrottle.get_rate", return_value="2/minute"), self._mock_httpx_transport(handler):
            r1 = self.client.post(self.url, data={"start": AUSTIN, "finish": DALLAS}, format="json")
            r2 = self.client.post(self.url, data={"start": AUSTIN, "finish": DALLAS}, format="json")
            r3 = self.client.post(self.url, data={"start": AUSTIN, "finish": DALLAS}, format="json")

        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r3.status_code, 429)
        self.assertEqual(r3.json()["error"]["code"], "RATE_LIMIT_EXCEEDED")


if __name__ == "__main__":
    unittest.main()
