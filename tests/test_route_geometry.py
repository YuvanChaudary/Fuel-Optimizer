"""Route geometry validation, linear referencing, and loop/bend tests."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from shapely import LineString, Point

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps.geospatial.config import METERS_PER_MILE
from apps.geospatial.corridor import query_route_corridor
from apps.geospatial.crs import project_from_conus, project_to_conus
from apps.geospatial.exceptions import InvalidCoordinateError, InvalidRouteGeometryError, UnsupportedRegionError
from apps.geospatial.route_geometry import project_station_onto_route, validate_and_project_route
from apps.geospatial.spatial_index import StationRecord, build_station_spatial_index


def _wgs_from_offset(origin_x: float, origin_y: float, dx_m: float, dy_m: float) -> tuple[float, float]:
    wgs = project_from_conus(origin_x + dx_m, origin_y + dy_m)
    return (wgs.longitude, wgs.latitude)


def _station_at_offset(
    station_id: str, origin_x: float, origin_y: float, dx_m: float, dy_m: float
) -> StationRecord:
    lon, lat = _wgs_from_offset(origin_x, origin_y, dx_m, dy_m)
    return StationRecord(
        station_id=station_id,
        name=f"Synthetic Route Station {station_id}",
        address="100 Route Rd",
        city="Testville",
        state="KS",
        rack_id="500",
        retail_price=3.33,
        latitude=lat,
        longitude=lon,
        geocode_source="synthetic_test_fixture",
        geocode_precision="synthetic",
        geocode_confidence="1.0",
        geocode_notes="Synthetic route test fixture",
    )


class TestRouteGeometry(unittest.TestCase):
    """Tests for route length, linear referencing, candidate ordering, bends, and loops."""

    def setUp(self) -> None:
        origin = project_to_conus(-97.0, 38.0)
        self.ox = origin.x_meters
        self.oy = origin.y_meters

    def test_23_to_25_and_27_28_straight_route_length_and_projection(self) -> None:
        # Straight east-west route of exact 10,000 m in EPSG:5070
        p0 = (-97.0, 38.0)
        p1 = _wgs_from_offset(self.ox, self.oy, 10_000.0, 0.0)
        proj_route = validate_and_project_route([p0, p1])

        self.assertAlmostEqual(proj_route.length_meters, 10_000.0, places=4)
        self.assertAlmostEqual(proj_route.length_miles, 10_000.0 / METERS_PER_MILE, places=6)

        # Station at x = +4,000 m along route, y = +1,609.344 m (exact 1.0 mile north)
        station_pt = Point(self.ox + 4_000.0, self.oy + METERS_PER_MILE)
        res = project_station_onto_route(station_pt, proj_route)

        self.assertAlmostEqual(res.route_distance_meters, 4_000.0, places=3)
        self.assertAlmostEqual(res.route_miles, 4_000.0 / METERS_PER_MILE, places=6)
        self.assertAlmostEqual(res.perpendicular_distance_meters, METERS_PER_MILE, places=3)
        self.assertAlmostEqual(res.perpendicular_distance_miles, 1.0, places=5)
        self.assertAlmostEqual(res.normalized_position, 0.4, places=5)

    def test_26_and_29_bent_route_projection_and_candidate_ordering(self) -> None:
        # L-shaped bent route: (0, 0) -> (10_000, 0) -> (10_000, 10_000) (total 20,000 m)
        coords = [
            _wgs_from_offset(self.ox, self.oy, 0.0, 0.0),
            _wgs_from_offset(self.ox, self.oy, 10_000.0, 0.0),
            _wgs_from_offset(self.ox, self.oy, 10_000.0, 10_000.0),
        ]
        proj_route = validate_and_project_route(LineString(coords))
        self.assertAlmostEqual(proj_route.length_meters, 20_000.0, places=3)

        # Station A on first segment (at 3,000 m along route), Station B on second segment (at 16,000 m along route)
        # Deliberately pass Station B before Station A in index input to verify sorting by route_miles.
        s_b = _station_at_offset("ST_B", self.ox, self.oy, 10_500.0, 6_000.0)
        s_a = _station_at_offset("ST_A", self.ox, self.oy, 3_000.0, 500.0)
        index = build_station_spatial_index([s_b, s_a])

        corridor = query_route_corridor(proj_route, index, corridor_miles=3.0)
        self.assertEqual([c.station_id for c in corridor.candidates], ["ST_A", "ST_B"])
        self.assertAlmostEqual(corridor.candidates[0].route_distance_meters, 3_000.0, places=2)
        self.assertAlmostEqual(corridor.candidates[1].route_distance_meters, 16_000.0, places=2)
        self.assertAlmostEqual(corridor.candidates[0].normalized_position, 0.15, places=4)
        self.assertAlmostEqual(corridor.candidates[1].normalized_position, 0.80, places=4)

    def test_30_invalid_route_geometry_rejected(self) -> None:
        # Empty LineString
        with self.assertRaises(InvalidRouteGeometryError):
            validate_and_project_route(LineString())
        # Single coordinate
        with self.assertRaises(InvalidRouteGeometryError):
            validate_and_project_route([(-97.0, 38.0)])
        # Non-finite coordinate
        with self.assertRaises(InvalidCoordinateError):
            validate_and_project_route([(-97.0, 38.0), (float("nan"), 39.0)])
        # Non-CONUS coordinate in route (Honolulu, HI)
        with self.assertRaises(UnsupportedRegionError):
            validate_and_project_route([(-97.0, 38.0), (-157.8583, 21.3069)])

    def test_31_loop_and_self_near_route_nearest_point_behavior(self) -> None:
        # Route that goes east 10 km, loops north 2 km, and returns west 10 km parallel (y=2000 m)
        coords = [
            _wgs_from_offset(self.ox, self.oy, 0.0, 0.0),
            _wgs_from_offset(self.ox, self.oy, 10_000.0, 0.0),
            _wgs_from_offset(self.ox, self.oy, 10_000.0, 2_000.0),
            _wgs_from_offset(self.ox, self.oy, 0.0, 2_000.0),
        ]
        proj_route = validate_and_project_route(coords)
        self.assertAlmostEqual(proj_route.length_meters, 22_000.0, places=2)

        # Station at (5_000, 1_500): 1,500 m from outbound leg (y=0) vs 500 m from return leg (y=2_000).
        # Documented policy: nearest projected point on the route is used -> return leg at 17,000 m.
        pt = Point(self.ox + 5_000.0, self.oy + 1_500.0)
        res = project_station_onto_route(pt, proj_route)
        self.assertAlmostEqual(res.perpendicular_distance_meters, 500.0, places=2)
        self.assertAlmostEqual(res.route_distance_meters, 17_000.0, places=2)


if __name__ == "__main__":
    unittest.main()
