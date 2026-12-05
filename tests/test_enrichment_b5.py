"""Production dataset enrichment, provenance, and reconciliation tests (Milestone 6 / Phase B5)."""

from __future__ import annotations

import csv
import hashlib
import json
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps.geospatial.config import GeospatialConfig
from apps.geospatial.crs import validate_conus_coordinate
from apps.geospatial.services import GeospatialService
from apps.geospatial.spatial_index import load_clean_stations_csv

EXPECTED_SOURCE_CSV_SHA256 = "c704371f141ded9c54df6c32d488a0ba2ceb589f88c936c967daa5330e0cd241"
EXPECTED_ACCEPTED_IDS = {"67682", "70549", "71774"}


class TestProductionEnrichmentB5(unittest.TestCase):
    """Verify regenerated production clean/unresolved datasets, provenance, and reconciliation."""

    def test_original_source_csv_integrity_unchanged(self) -> None:
        source_csv = PROJECT_ROOT / "data" / "fuel-prices-for-be-assessment.csv"
        if not source_csv.exists():
            self.skipTest("Raw OPIS assessment CSV is excluded from public Git distribution.")
        actual_sha = hashlib.sha256(source_csv.read_bytes()).hexdigest()
        self.assertEqual(actual_sha, EXPECTED_SOURCE_CSV_SHA256)

    def test_production_clean_dataset_has_three_address_interpolated_records_and_full_provenance(self) -> None:
        clean_csv = PROJECT_ROOT / "data" / "fuel_stations_clean.csv"
        stations = load_clean_stations_csv(clean_csv)
        self.assertEqual(len(stations), 3)
        self.assertEqual({s.station_id for s in stations}, EXPECTED_ACCEPTED_IDS)

        for station in stations:
            # Valid finite CONUS coordinate
            validate_conus_coordinate(longitude=station.longitude, latitude=station.latitude)
            # Strict precision classification: address_interpolated only, never station_specific_verified
            self.assertEqual(station.geocode_source, "US_Census_Bureau_Batch_Geocoder")
            self.assertEqual(station.geocode_precision, "address_interpolated")
            self.assertNotEqual(station.geocode_precision, "station_specific_verified")
            self.assertEqual(station.geocode_confidence, "")
            self.assertIn("TIGER_ID=", station.geocode_notes)
            self.assertIn("RawRef=data/census_geocoding_raw/", station.geocode_notes)

        station_specific_count = sum(1 for s in stations if s.geocode_precision == "station_specific_verified")
        self.assertEqual(station_specific_count, 0)

    def test_production_reconciliation_6626_and_quality_report_consistency(self) -> None:
        clean_csv = PROJECT_ROOT / "data" / "fuel_stations_clean.csv"
        unresolved_csv = PROJECT_ROOT / "data" / "unresolved_stations.csv"
        enrichment_csv = PROJECT_ROOT / "data" / "station_coordinates_verified.csv"
        report_json = PROJECT_ROOT / "data" / "data_quality_report.json"

        with clean_csv.open("r", encoding="utf-8", newline="") as fh:
            clean_ids = [r["OPIS Truckstop ID"].strip() for r in csv.DictReader(fh)]
        with enrichment_csv.open("r", encoding="utf-8", newline="") as fh:
            enrich_ids = [r["OPIS Truckstop ID"].strip() for r in csv.DictReader(fh)]

        self.assertEqual(len(clean_ids), 3)
        self.assertEqual(len(set(clean_ids)), 3)
        self.assertEqual(len(enrich_ids), 3)
        self.assertEqual(set(enrich_ids), EXPECTED_ACCEPTED_IDS)

        if unresolved_csv.exists():
            with unresolved_csv.open("r", encoding="utf-8", newline="") as fh:
                unresolved_rows = list(csv.DictReader(fh))
                unresolved_ids = [r["OPIS Truckstop ID"].strip() for r in unresolved_rows]
            self.assertEqual(len(unresolved_ids), 6623)
            self.assertEqual(len(set(unresolved_ids)), 6623)
            self.assertIn("72350", set(unresolved_ids))
            self.assertEqual(set(clean_ids) & set(unresolved_ids), set())
            self.assertEqual(len(clean_ids) + len(unresolved_ids), 6626)

        report = json.loads(report_json.read_text(encoding="utf-8"))
        self.assertTrue(report["coordinate_enrichment"]["enrichment_file_supplied"])
        self.assertEqual(report["coordinate_enrichment"]["enrichment_records_count"], 3)
        self.assertEqual(report["coordinate_enrichment"]["accepted_coordinate_station_count"], 3)
        self.assertEqual(report["coordinate_enrichment"]["unresolved_station_count"], 6623)
        self.assertEqual(report["us_deduplication"]["identity_conflict_groups"], 0)
        self.assertEqual(report["output_reconciliation"]["clean_output_rows"], 3)
        self.assertEqual(report["output_reconciliation"]["unresolved_output_rows"], 6623)

    def test_geospatial_service_indexes_three_production_stations_and_matches_corridor(self) -> None:
        prod_clean = PROJECT_ROOT / "data" / "fuel_stations_clean.csv"
        svc = GeospatialService(config=GeospatialConfig(clean_stations_path=prod_clean))

        # Route passing near OPIS 71774 (Carrollton, IL: 39.29072, -90.40701)
        res = svc.find_corridor_candidates([(-90.60, 39.29), (-90.20, 39.29)], corridor_miles=3.0)
        self.assertEqual(res.indexed_station_count, 3)
        self.assertEqual([c.station_id for c in res.candidates], ["71774"])


if __name__ == "__main__":
    unittest.main()
