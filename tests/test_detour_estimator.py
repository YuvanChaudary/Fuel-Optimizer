"""Access/egress detour estimation, effective leg-distance, and service tests."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps.geospatial.config import GeospatialConfig, METERS_PER_MILE
from apps.geospatial.detour_estimator import (
    RouteNode,
    calculate_effective_leg_distance,
    estimate_station_detour,
)
from apps.geospatial.exceptions import InvalidDetourParameterError, InvalidLegTransitionError
from apps.geospatial.services import GeospatialService


class TestDetourEstimatorAndLegDistance(unittest.TestCase):
    """Tests for symmetric/asymmetric detours, overrides, and leg-distance contract."""

    def test_32_default_symmetric_access_egress(self) -> None:
        # 1.5 miles perpendicular offset in meters
        perp_m = 1.5 * METERS_PER_MILE
        est = estimate_station_detour(perpendicular_distance_meters=perp_m)
        self.assertAlmostEqual(est.access_miles, 1.5, places=12)
        self.assertAlmostEqual(est.egress_miles, 1.5, places=12)
        self.assertEqual(est.access_factor, 1.0)
        self.assertEqual(est.egress_factor, 1.0)
        self.assertEqual(est.detour_estimation_method, "symmetric_perpendicular_offset_approximation")
        self.assertFalse(est.is_verified_override)

    def test_33_different_access_and_egress_factors(self) -> None:
        perp_m = 2.0 * METERS_PER_MILE
        est = estimate_station_detour(
            perpendicular_distance_meters=perp_m,
            access_factor=1.25,
            egress_factor=1.5,
        )
        self.assertAlmostEqual(est.perpendicular_distance_miles, 2.0, places=12)
        self.assertAlmostEqual(est.access_miles, 2.5, places=12)
        self.assertAlmostEqual(est.egress_miles, 3.0, places=12)

    def test_34_zero_perpendicular_distance(self) -> None:
        est = estimate_station_detour(perpendicular_distance_meters=0.0)
        self.assertEqual(est.access_miles, 0.0)
        self.assertEqual(est.egress_miles, 0.0)

    def test_35_invalid_negative_or_non_finite_factors_rejected(self) -> None:
        with self.assertRaises(InvalidDetourParameterError):
            estimate_station_detour(100.0, access_factor=-0.1)
        with self.assertRaises(InvalidDetourParameterError):
            estimate_station_detour(100.0, egress_factor=-1.0)
        with self.assertRaises(InvalidDetourParameterError):
            estimate_station_detour(-1.0)
        with self.assertRaises(InvalidDetourParameterError):
            estimate_station_detour(100.0, access_factor=float("nan"))

    def test_36_explicit_verified_override_preserved(self) -> None:
        est = estimate_station_detour(
            perpendicular_distance_meters=1.0 * METERS_PER_MILE,
            access_factor=1.0,
            egress_factor=1.0,
            verified_access_miles=1.8,
            verified_egress_miles=2.1,
        )
        self.assertTrue(est.is_verified_override)
        self.assertEqual(est.detour_estimation_method, "explicit_verified_override")
        self.assertAlmostEqual(est.access_miles, 1.8, places=12)
        self.assertAlmostEqual(est.egress_miles, 2.1, places=12)

        with self.assertRaises(InvalidDetourParameterError):
            estimate_station_detour(100.0, verified_access_miles=-0.5)

    def test_37_to_39_and_42_effective_leg_distance_formula(self) -> None:
        # 37 & 42. Start and finish default to zero detours
        start = RouteNode(node_id="start", route_miles=0.0, node_type="start")
        finish = RouteNode(node_id="finish", route_miles=200.0, node_type="finish")
        self.assertEqual(start.access_miles, 0.0)
        self.assertEqual(start.egress_miles, 0.0)
        self.assertEqual(finish.access_miles, 0.0)
        self.assertEqual(finish.egress_miles, 0.0)
        self.assertAlmostEqual(calculate_effective_leg_distance(start, finish), 200.0, places=12)

        # 38 & 39. Match the exact numerical example in docs/04_FUEL_OPTIMIZER.md:
        # Start(0) -> A(100, access=1.5, egress=1.5) -> B(190, access=1.5, egress=1.5) -> Finish(200)
        station_a = RouteNode(node_id="A", route_miles=100.0, access_miles=1.5, egress_miles=1.5)
        station_b = RouteNode(node_id="B", route_miles=190.0, access_miles=1.5, egress_miles=1.5)

        leg_start_a = calculate_effective_leg_distance(start, station_a)
        leg_a_b = calculate_effective_leg_distance(station_a, station_b)
        leg_b_finish = calculate_effective_leg_distance(station_b, finish)

        self.assertAlmostEqual(leg_start_a, 101.5, places=12)
        self.assertAlmostEqual(leg_a_b, 93.0, places=12)
        self.assertAlmostEqual(leg_b_finish, 11.5, places=12)
        self.assertAlmostEqual(leg_start_a + leg_a_b + leg_b_finish, 206.0, places=12)

    def test_40_and_41_negative_progress_and_invalid_detours_rejected(self) -> None:
        a = RouteNode(node_id="A", route_miles=150.0, access_miles=1.0, egress_miles=1.0)
        b = RouteNode(node_id="B", route_miles=100.0, access_miles=1.0, egress_miles=1.0)
        with self.assertRaises(InvalidLegTransitionError):
            calculate_effective_leg_distance(a, b)

        bad_neg = RouteNode(node_id="C", route_miles=200.0, access_miles=-0.5, egress_miles=1.0)
        with self.assertRaises(InvalidLegTransitionError):
            calculate_effective_leg_distance(a, bad_neg)

        bad_nan = RouteNode(node_id="D", route_miles=200.0, access_miles=1.0, egress_miles=float("inf"))
        with self.assertRaises(InvalidLegTransitionError):
            calculate_effective_leg_distance(a, bad_nan)

    def test_geospatial_service_handles_empty_production_dataset(self) -> None:
        import csv
        from apps.geospatial.spatial_index import REQUIRED_CLEAN_STATION_COLUMNS

        with tempfile.TemporaryDirectory() as tmpdir:
            empty_clean = Path(tmpdir) / "empty_clean.csv"
            with empty_clean.open("w", encoding="utf-8", newline="") as fh:
                csv.writer(fh).writerow(REQUIRED_CLEAN_STATION_COLUMNS)

            svc = GeospatialService(config=GeospatialConfig(clean_stations_path=empty_clean))
            self.assertFalse(svc.get_index_status()["initialized"])

            res = svc.find_corridor_candidates([(-97.7431, 30.2672), (-96.7970, 32.7767)])
            self.assertTrue(svc.get_index_status()["initialized"])
            self.assertEqual(res.indexed_station_count, 0)
            self.assertEqual(res.candidates, ())


if __name__ == "__main__":
    unittest.main()
