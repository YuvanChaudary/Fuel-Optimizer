"""CRS validation and projection tests (EPSG:4326 <-> EPSG:5070)."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps.geospatial.crs import (
    get_from_conus_transformer,
    get_to_conus_transformer,
    meters_to_miles,
    miles_to_meters,
    project_from_conus,
    project_to_conus,
)
from apps.geospatial.exceptions import InvalidCoordinateError, UnsupportedRegionError


class TestCRSAndScope(unittest.TestCase):
    """Tests for axis order, always_xy=True, roundtrip accuracy, and CONUS bounds."""

    def test_01_and_02_axis_order_and_always_xy_verified(self) -> None:
        to_conus = get_to_conus_transformer()
        from_conus = get_from_conus_transformer()
        # With always_xy=True, pyproj maps EPSG:4326 to OGC:CRS84 (lon, lat axis order)
        self.assertIn(to_conus.source_crs.to_authority(), {("OGC", "CRS84"), ("EPSG", "4326")})
        self.assertEqual(to_conus.source_crs.axis_info[0].direction, "east")
        self.assertEqual(to_conus.source_crs.axis_info[1].direction, "north")
        self.assertEqual(to_conus.target_crs.to_authority(), ("EPSG", "5070"))
        self.assertEqual(from_conus.source_crs.to_authority(), ("EPSG", "5070"))
        self.assertIn(from_conus.target_crs.to_authority(), {("OGC", "CRS84"), ("EPSG", "4326")})
        self.assertEqual(from_conus.target_crs.axis_info[0].direction, "east")
        self.assertEqual(from_conus.target_crs.axis_info[1].direction, "north")

        # Austin, TX: lon = -97.7431 (x), lat = 30.2672 (y) -> negative x (west of -96 central meridian)
        proj = project_to_conus(longitude=-97.7431, latitude=30.2672)
        self.assertLess(proj.x_meters, 0.0)
        self.assertGreater(proj.y_meters, 0.0)

        # East coast (New York: lon = -74.0060, lat = 40.7128) must have positive x in EPSG:5070
        ny_proj = project_to_conus(longitude=-74.0060, latitude=40.7128)
        self.assertGreater(ny_proj.x_meters, 0.0)
        self.assertGreater(ny_proj.y_meters, proj.y_meters)

        # Direct call on transformer must match (lon, lat) -> (x, y)
        direct_x, direct_y = to_conus.transform(-97.7431, 30.2672)
        self.assertAlmostEqual(direct_x, proj.x_meters, places=9)
        self.assertAlmostEqual(direct_y, proj.y_meters, places=9)

        # Passing (lat, lon) swapped would put lat=30.2672 (east hemisphere) and lon=-97.7431 (invalid lat < -90)
        with self.assertRaises(InvalidCoordinateError):
            project_to_conus(longitude=30.2672, latitude=-97.7431)

        # Verify reverse transformer uses always_xy=True as well
        rev_lon, rev_lat = from_conus.transform(proj.x_meters, proj.y_meters)
        self.assertAlmostEqual(rev_lon, -97.7431, places=6)
        self.assertAlmostEqual(rev_lat, 30.2672, places=6)

    def test_03_and_04_conus_projection_and_reverse_roundtrip(self) -> None:
        # Synthetic CONUS test points across west, central, and east US
        conus_points = [
            (-122.4194, 37.7749),  # San Francisco, CA
            (-97.7431, 30.2672),   # Austin, TX
            (-87.6298, 41.8781),   # Chicago, IL
            (-74.0060, 40.7128),   # New York, NY
        ]
        for lon, lat in conus_points:
            proj = project_to_conus(longitude=lon, latitude=lat)
            self.assertTrue(math.isfinite(proj.x_meters))
            self.assertTrue(math.isfinite(proj.y_meters))
            self.assertEqual(proj.crs, "EPSG:5070")

            recovered = project_from_conus(proj.x_meters, proj.y_meters)
            self.assertAlmostEqual(recovered.longitude, lon, places=7)
            self.assertAlmostEqual(recovered.latitude, lat, places=7)

    def test_05_invalid_latitude_rejected(self) -> None:
        for bad_lat in (-90.1, 90.1, "35.0", None, True):
            with self.assertRaises(InvalidCoordinateError):
                project_to_conus(longitude=-97.0, latitude=bad_lat)

    def test_06_invalid_longitude_rejected(self) -> None:
        for bad_lon in (-180.1, 180.1, "-97.0", None, False):
            with self.assertRaises(InvalidCoordinateError):
                project_to_conus(longitude=bad_lon, latitude=35.0)

    def test_07_nan_and_infinity_rejected(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(InvalidCoordinateError):
                project_to_conus(longitude=bad, latitude=35.0)
            with self.assertRaises(InvalidCoordinateError):
                project_to_conus(longitude=-97.0, latitude=bad)
            with self.assertRaises(InvalidCoordinateError):
                project_from_conus(x_meters=bad, y_meters=0.0)
            with self.assertRaises(InvalidCoordinateError):
                project_from_conus(x_meters=0.0, y_meters=bad)

    def test_08_non_conus_alaska_hawaii_territories_rejected(self) -> None:
        non_conus_points = [
            (-149.9003, 61.2181),  # Anchorage, AK
            (-157.8583, 21.3069),  # Honolulu, HI
            (-66.1057, 18.4655),   # San Juan, PR
            (-170.7020, -14.2710), # American Samoa
            (-114.0719, 51.0447),  # Calgary, AB (lat > 49.384358)
        ]
        for lon, lat in non_conus_points:
            with self.assertRaises(UnsupportedRegionError):
                project_to_conus(longitude=lon, latitude=lat)

    def test_meter_mile_conversions(self) -> None:
        self.assertAlmostEqual(miles_to_meters(3.0), 3.0 * 1609.344, places=9)
        self.assertAlmostEqual(meters_to_miles(1609.344), 1.0, places=9)


if __name__ == "__main__":
    unittest.main()
