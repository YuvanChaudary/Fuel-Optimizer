"""Spatial index (Shapely STRtree) unit, lifecycle, and concurrency tests."""

from __future__ import annotations

import csv
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from shapely import box

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps.geospatial.crs import project_to_conus
from apps.geospatial.exceptions import StationDatasetError
from apps.geospatial.spatial_index import (
    REQUIRED_CLEAN_STATION_COLUMNS,
    SpatialIndexManager,
    StationRecord,
    build_station_spatial_index,
    load_clean_stations_csv,
)


def _synthetic_station(
    station_id: str,
    lon: float,
    lat: float,
    price: float = 3.25,
    name: str = "Synthetic Test Station",
) -> StationRecord:
    """Create an isolated synthetic station record for unit testing."""
    return StationRecord(
        station_id=station_id,
        name=name,
        address="100 Test Hwy",
        city="Testville",
        state="TX",
        rack_id="100",
        retail_price=price,
        latitude=lat,
        longitude=lon,
        geocode_source="synthetic_test_fixture",
        geocode_precision="synthetic",
        geocode_confidence="1.0",
        geocode_notes="Synthetic fixture — not production data",
    )


def _write_clean_csv(path: Path, stations: list[StationRecord]) -> None:
    """Write synthetic stations to a temporary clean CSV fixture."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=REQUIRED_CLEAN_STATION_COLUMNS, lineterminator="\n"
        )
        writer.writeheader()
        for s in stations:
            writer.writerow(
                {
                    "OPIS Truckstop ID": s.station_id,
                    "Truckstop Name": s.name,
                    "Address": s.address,
                    "City": s.city,
                    "State": s.state,
                    "Rack ID": s.rack_id,
                    "Retail Price": str(s.retail_price),
                    "Latitude": str(s.latitude),
                    "Longitude": str(s.longitude),
                    "Geocode_Source": s.geocode_source,
                    "Geocode_Precision": s.geocode_precision,
                    "Geocode_Confidence": s.geocode_confidence,
                    "Geocode_Notes": s.geocode_notes,
                }
            )


class TestStationSpatialIndex(unittest.TestCase):
    """Tests covering STRtree construction, queries, empty datasets, and lazy caching."""

    def test_09_to_13_index_build_query_metadata_and_empty_dataset(self) -> None:
        # 10. Empty dataset
        empty_index = build_station_spatial_index([])
        self.assertTrue(empty_index.is_empty)
        self.assertEqual(empty_index.count, 0)
        self.assertEqual(empty_index.query(box(-1000, -1000, 1000, 1000)), [])

        # Also verify a zero-row clean CSV fixture loads cleanly with 0 stations
        with tempfile.TemporaryDirectory() as tmpdir:
            empty_csv = Path(tmpdir) / "empty_clean.csv"
            _write_clean_csv(empty_csv, [])
            empty_stations = load_clean_stations_csv(empty_csv)
            self.assertEqual(len(empty_stations), 0)

        # 9, 11, 12, 13. Valid synthetic CONUS stations
        s_austin = _synthetic_station("101", lon=-97.7431, lat=30.2672, price=3.19, name="Austin Synthetic")
        s_dallas = _synthetic_station("102", lon=-96.7970, lat=32.7767, price=3.29, name="Dallas Synthetic")
        index = build_station_spatial_index([s_austin, s_dallas])

        self.assertFalse(index.is_empty)
        self.assertEqual(index.count, 2)

        austin_proj = project_to_conus(-97.7431, 30.2672)
        search_box = box(
            austin_proj.x_meters - 5000.0,
            austin_proj.y_meters - 5000.0,
            austin_proj.x_meters + 5000.0,
            austin_proj.y_meters + 5000.0,
        )
        hits = index.query(search_box)
        self.assertEqual([h.station.station_id for h in hits], ["101"])
        # Original metadata & WGS84 coordinates preserved
        self.assertEqual(hits[0].station.name, "Austin Synthetic")
        self.assertEqual(hits[0].station.retail_price, 3.19)
        self.assertEqual(hits[0].station.latitude, 30.2672)
        self.assertEqual(hits[0].station.longitude, -97.7431)
        self.assertEqual(hits[0].station.geocode_source, "synthetic_test_fixture")

        # Box far away in ocean/elsewhere returns nothing
        far_box = box(
            austin_proj.x_meters + 2_000_000.0,
            austin_proj.y_meters + 2_000_000.0,
            austin_proj.x_meters + 2_010_000.0,
            austin_proj.y_meters + 2_010_000.0,
        )
        self.assertEqual(index.query(far_box), [])

    def test_14_to_16_lazy_reuse_invalidation_and_concurrency(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "clean.csv"
            _write_clean_csv(
                csv_path,
                [_synthetic_station("201", lon=-97.7431, lat=30.2672)],
            )

            manager = SpatialIndexManager()
            self.assertFalse(manager.is_initialized)
            self.assertEqual(manager.build_count, 0)

            # 16. Concurrent initialization must build exactly once
            barrier = threading.Barrier(8)

            def worker() -> int:
                barrier.wait()
                idx = manager.get_index(csv_path=csv_path, dataset_version="v1")
                return id(idx)

            with ThreadPoolExecutor(max_workers=8) as pool:
                object_ids = list(pool.map(lambda _: worker(), range(8)))

            self.assertEqual(len(set(object_ids)), 1)
            self.assertEqual(manager.build_count, 1)

            # 14. Repeated calls reuse exact same cached instance
            idx_first = manager.get_index(csv_path=csv_path, dataset_version="v1")
            idx_second = manager.get_index(csv_path=csv_path, dataset_version="v1")
            self.assertIs(idx_first, idx_second)
            self.assertEqual(manager.build_count, 1)

            # 15. Dataset version change invalidates previous index and rebuilds
            idx_v2 = manager.get_index(csv_path=csv_path, dataset_version="v2")
            self.assertIsNot(idx_first, idx_v2)
            self.assertEqual(manager.build_count, 2)

            # Explicit invalidation also forces rebuild on next access
            manager.invalidate()
            self.assertFalse(manager.is_initialized)
            idx_v2_rebuilt = manager.get_index(csv_path=csv_path, dataset_version="v2")
            self.assertIsNot(idx_v2, idx_v2_rebuilt)
            self.assertEqual(manager.build_count, 3)

    def test_duplicate_station_id_rejected(self) -> None:
        s1 = _synthetic_station("301", lon=-97.7431, lat=30.2672)
        s2 = _synthetic_station("301", lon=-97.8000, lat=30.3000)
        with self.assertRaises(StationDatasetError):
            build_station_spatial_index([s1, s2])


if __name__ == "__main__":
    unittest.main()
