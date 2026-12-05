"""Route corridor filtering tests (buffer metric conversion and exact checks)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from shapely import LineString

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps.geospatial.config import DEFAULT_CORRIDOR_MILES, METERS_PER_MILE
from apps.geospatial.corridor import query_route_corridor
from apps.geospatial.crs import project_from_conus, project_to_conus
from apps.geospatial.route_geometry import validate_and_project_route
from apps.geospatial.spatial_index import StationRecord, build_station_spatial_index


def _station_from_conus(station_id: str, x_m: float, y_m: float, price: float = 3.20) -> StationRecord:
    """Build a synthetic WGS84 StationRecord from known EPSG:5070 meter offsets."""
    wgs = project_from_conus(x_m, y_m)
    return StationRecord(
        station_id=station_id,
        name=f"Synthetic Corridor Station {station_id}",
        address="100 Corridor Way",
        city="Testville",
        state="KS",
        rack_id="500",
        retail_price=price,
        latitude=wgs.latitude,
        longitude=wgs.longitude,
        geocode_source="synthetic_test_fixture",
        geocode_precision="synthetic",
        geocode_confidence="1.0",
        geocode_notes="Synthetic corridor fixture",
    )


class TestRouteCorridor(unittest.TestCase):
    """Tests for 3-mile metric corridor, exact buffer filtering, custom widths, and empty index."""

    def setUp(self) -> None:
        # Build a ~20-mile diagonal route near central CONUS (around (-97.0, 38.0))
        origin = project_to_conus(-97.0, 38.0)
        self.origin_x = origin.x_meters
        self.origin_y = origin.y_meters
        end_wgs = project_from_conus(self.origin_x + 20_000.0, self.origin_y + 20_000.0)
        self.route = LineString([(-97.0, 38.0), (end_wgs.longitude, end_wgs.latitude)])
        self.projected_route = validate_and_project_route(self.route)

    def test_17_default_three_mile_corridor_converted_to_meters(self) -> None:
        empty_idx = build_station_spatial_index([])
        res = query_route_corridor(self.route, empty_idx)
        self.assertEqual(res.corridor_miles, DEFAULT_CORRIDOR_MILES)
        self.assertAlmostEqual(res.corridor_meters, 3.0 * METERS_PER_MILE, places=6)

    def test_18_to_20_corridor_retention_exclusion_and_exact_bbox_filtering(self) -> None:
        # Midpoint along diagonal is (origin_x + 10000, origin_y + 10000).
        # 1) Inside corridor (~1.0 mile perpendicular offset): perpendicular unit vector is (-1/sqrt(2), 1/sqrt(2))
        in_offset_m = 1.0 * METERS_PER_MILE
        inv_sqrt2 = 1.0 / (2.0 ** 0.5)
        s_inside = _station_from_conus(
            "IN_1MI",
            self.origin_x + 10_000.0 - in_offset_m * inv_sqrt2,
            self.origin_y + 10_000.0 + in_offset_m * inv_sqrt2,
        )

        # 2) Inside corridor bounding box (envelope of diagonal corridor) yet OUTSIDE 3-mile buffer!
        # Corner (origin_x + 19_000, origin_y + 1_000) is inside the diagonal route's [0..20000]x[0..20000]
        # bounding box, and its perpendicular distance to line y=x is 18_000 / sqrt(2) ~= 12,728 m (~7.9 miles > 3 miles).
        s_bbox_only = _station_from_conus(
            "BBOX_OUTSIDE",
            self.origin_x + 19_000.0,
            self.origin_y + 1_000.0,
        )

        # 3) Far outside both bounding box and corridor
        s_far = _station_from_conus(
            "FAR_OUT",
            self.origin_x + 80_000.0,
            self.origin_y - 40_000.0,
        )

        index = build_station_spatial_index([s_inside, s_bbox_only, s_far])
        res = query_route_corridor(self.route, index, corridor_miles=3.0)

        # STRtree bbox query must have matched BOTH IN_1MI and BBOX_OUTSIDE (proving bbox overlap),
        # while exact geometry filtering retained ONLY IN_1MI!
        self.assertEqual(res.bounding_box_candidate_count, 2)
        self.assertEqual([c.station_id for c in res.candidates], ["IN_1MI"])
        self.assertAlmostEqual(res.candidates[0].perpendicular_distance_miles, 1.0, places=3)

    def test_21_custom_corridor_width(self) -> None:
        # Station at 4.0 miles perpendicular offset: excluded at 3.0 mi, included at 5.0 mi.
        offset_4mi = 4.0 * METERS_PER_MILE
        inv_sqrt2 = 1.0 / (2.0 ** 0.5)
        s_4mi = _station_from_conus(
            "MID_4MI",
            self.origin_x + 10_000.0 - offset_4mi * inv_sqrt2,
            self.origin_y + 10_000.0 + offset_4mi * inv_sqrt2,
        )
        index = build_station_spatial_index([s_4mi])

        res_3 = query_route_corridor(self.route, index, corridor_miles=3.0)
        res_5 = query_route_corridor(self.route, index, corridor_miles=5.0)
        self.assertEqual(len(res_3.candidates), 0)
        self.assertEqual([c.station_id for c in res_5.candidates], ["MID_4MI"])

    def test_22_empty_spatial_index_returns_empty_result_without_error(self) -> None:
        empty_index = build_station_spatial_index([])
        res = query_route_corridor(self.route, empty_index)
        self.assertEqual(res.indexed_station_count, 0)
        self.assertEqual(res.bounding_box_candidate_count, 0)
        self.assertEqual(res.candidates, ())
        self.assertIn("No stations", res.message)


if __name__ == "__main__":
    unittest.main()
