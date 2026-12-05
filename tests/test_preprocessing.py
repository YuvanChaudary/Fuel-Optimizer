"""Unit and integration tests for Milestone 1 fuel station preprocessing."""

from __future__ import annotations

import contextlib
import csv
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts import preprocess_stations as pp


def _write_csv_fixture(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    """Write a synthetic CSV fixture for testing."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(headers)
        writer.writerows(rows)


def _read_csv_dicts(path: Path) -> list[dict[str, str]]:
    """Read a CSV output file into a list of row dicts."""
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


SOURCE_HEADERS = list(pp.REQUIRED_SOURCE_COLUMNS)
ENRICHMENT_HEADERS = list(pp.REQUIRED_ENRICHMENT_COLUMNS)


class TestPreprocessingPipeline(unittest.TestCase):
    """Test suite covering all Milestone 1 preprocessing and reconciliation rules."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        self.input_csv = self.tmp / "source.csv"
        self.enrichment_csv = self.tmp / "enrichment.csv"
        self.output_dir = self.tmp / "out"

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_01_required_column_validation_passes(self) -> None:
        pp.validate_source_columns(SOURCE_HEADERS)

    def test_02_missing_required_column_raises_and_cli_fails(self) -> None:
        bad_headers = [c for c in SOURCE_HEADERS if c != "Rack ID"]
        with self.assertRaises(ValueError):
            pp.validate_source_columns(bad_headers)

        _write_csv_fixture(
            self.input_csv,
            bad_headers,
            [["100", "Station A", "I-10", "Austin", "TX", "3.25"]],
        )
        with contextlib.redirect_stderr(io.StringIO()):
            exit_code = pp.main(
                ["--input", str(self.input_csv), "--output-dir", str(self.output_dir)]
            )
        self.assertNotEqual(exit_code, 0)

    def test_03_whitespace_and_04_state_code_normalization(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [
                [" 10 ", "  Pilot #1  ", "  I-40 Exit 1  ", " Amarillo  ", " tx ", " 585 ", " 3.19 "],
            ],
        )
        report = pp.run_preprocessing(self.input_csv, self.output_dir)
        rows = _read_csv_dicts(self.output_dir / "unresolved_stations.csv")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["OPIS Truckstop ID"], "10")
        self.assertEqual(rows[0]["Truckstop Name"], "Pilot #1")
        self.assertEqual(rows[0]["Address"], "I-40 Exit 1")
        self.assertEqual(rows[0]["City"], "Amarillo")
        self.assertEqual(rows[0]["State"], "TX")
        self.assertEqual(rows[0]["Rack ID"], "585")
        self.assertEqual(report["geographic_classification"]["us_total_rows_before_deduplication"], 1)

    def test_05_canadian_province_exclusion(self) -> None:
        ca_rows = [
            [str(i + 1), f"CA Stop {i}", "HWY 1", "City", code, "100", "4.50"]
            for i, code in enumerate(sorted(pp.CANADIAN_PROVINCE_CODES))
        ]
        us_row = ["999", "US Stop", "I-10", "El Paso", "TX", "640", "3.10"]
        _write_csv_fixture(self.input_csv, SOURCE_HEADERS, ca_rows + [us_row])

        report = pp.run_preprocessing(self.input_csv, self.output_dir)
        geo = report["geographic_classification"]
        self.assertEqual(geo["canadian_rows_excluded"], 9)
        self.assertEqual(geo["us_total_rows_before_deduplication"], 1)
        self.assertEqual(geo["unexpected_state_rows"], 0)

    def test_06_unexpected_state_code_classification(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [
                ["1", "PR Stop", "PR-2", "San Juan", "PR", "10", "3.50"],
                ["2", "Unknown Stop", "Hwy 9", "Nowhere", "ZZ", "10", "3.50"],
                ["3", "Valid US", "I-95", "Miami", "FL", "95", "3.40"],
            ],
        )
        report = pp.run_preprocessing(self.input_csv, self.output_dir)
        geo = report["geographic_classification"]
        self.assertEqual(geo["unexpected_state_rows"], 2)
        self.assertEqual(geo["unexpected_state_codes"], ["PR", "ZZ"])
        self.assertEqual(geo["us_total_rows_before_deduplication"], 1)
        unexpected = _read_csv_dicts(self.output_dir / "unexpected_state_records.csv")
        self.assertEqual(len(unexpected), 2)

    def test_07_to_10_duplicate_metrics_calculations(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [
                # ID 1: 3 US rows
                ["1", "Station One", "I-10", "Houston", "TX", "100", "3.20"],
                ["1", "Station One A", "I-10", "Houston", "TX", "100", "3.10"],
                ["1", "Station One B", "I-10", "Houston", "TX", "100", "3.30"],
                # ID 2: 2 US rows
                ["2", "Station Two", "I-20", "Dallas", "TX", "200", "3.00"],
                ["2", "Station Two", "I-20", "Dallas", "TX", "200", "3.05"],
                # ID 3: 1 US row (unique)
                ["3", "Station Three", "I-35", "Austin", "TX", "300", "2.95"],
                # ID 4: 2 Canadian rows
                ["4", "CA Station", "HWY 1", "Calgary", "AB", "50", "4.50"],
                ["4", "CA Station", "HWY 1", "Calgary", "AB", "50", "4.60"],
            ],
        )
        report = pp.run_preprocessing(self.input_csv, self.output_dir)
        audit = report["source_audit"]
        dedup = report["us_deduplication"]

        self.assertEqual(audit["raw_total_rows"], 8)
        self.assertEqual(audit["raw_unique_opis_ids"], 4)
        self.assertEqual(audit["raw_duplicate_excess_rows"], 4)

        self.assertEqual(report["geographic_classification"]["us_total_rows_before_deduplication"], 6)
        self.assertEqual(dedup["us_unique_opis_ids"], 3)
        self.assertEqual(dedup["us_duplicate_excess_rows"], 3)
        self.assertEqual(dedup["us_duplicate_id_groups"], 2)
        self.assertEqual(dedup["us_rows_belonging_to_duplicate_ids"], 5)

    def test_11_consistent_identity_fields(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [
                ["10", "Pilot", " I-80 Exit 5 ", "Des Moines ", "ia", "320", "3.10"],
                ["10", "Pilot Travel Center", "I-80 Exit 5", "Des Moines", "IA", "320", "3.20"],
            ],
        )
        report = pp.run_preprocessing(self.input_csv, self.output_dir)
        self.assertEqual(report["us_deduplication"]["identity_conflict_groups"], 0)
        self.assertEqual(report["us_deduplication"]["deduplicated_us_station_count"], 1)

    def test_12_to_16_conflicting_identity_fields_excluded(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [
                # Conflicting Address
                ["10", "A", "100 Main St", "Austin", "TX", "1", "3.00"],
                ["10", "A", "200 Main St", "Austin", "TX", "1", "3.10"],
                # Conflicting City
                ["20", "B", "I-10", "Austin", "TX", "2", "3.00"],
                ["20", "B", "I-10", "Round Rock", "TX", "2", "3.10"],
                # Conflicting State
                ["30", "C", "I-40", "Texarkana", "TX", "3", "3.00"],
                ["30", "C", "I-40", "Texarkana", "AR", "3", "3.10"],
                # Conflicting Rack ID
                ["40", "D", "I-35", "Waco", "TX", "4", "3.00"],
                ["40", "D", "I-35", "Waco", "TX", "5", "3.10"],
                # Clean group
                ["50", "Valid Station", "I-10", "El Paso", "TX", "640", "3.05"],
            ],
        )
        _write_csv_fixture(
            self.enrichment_csv,
            ENRICHMENT_HEADERS,
            [
                ["10", "30.2672", "-97.7431", "poi", "rooftop", "high", ""],
                ["50", "31.7619", "-106.4850", "poi", "rooftop", "high", ""],
            ],
        )
        report = pp.run_preprocessing(self.input_csv, self.output_dir, self.enrichment_csv)
        dedup = report["us_deduplication"]

        self.assertEqual(dedup["identity_conflict_groups"], 4)
        self.assertEqual(dedup["identity_conflict_rows"], 8)
        self.assertEqual(dedup["deduplicated_us_station_count"], 1)

        clean = _read_csv_dicts(self.output_dir / "fuel_stations_clean.csv")
        self.assertEqual([r["OPIS Truckstop ID"] for r in clean], ["50"])

        conflicts = _read_csv_dicts(self.output_dir / "conflicting_stations.csv")
        self.assertEqual(len(conflicts), 4)
        conflict_map = {r["OPIS Truckstop ID"]: r["Conflicting_Fields"] for r in conflicts}
        self.assertEqual(conflict_map["10"], "Address")
        self.assertEqual(conflict_map["20"], "City")
        self.assertEqual(conflict_map["30"], "State")
        self.assertEqual(conflict_map["40"], "Rack ID")

    def test_17_longest_name_and_18_lexicographic_tie_break(self) -> None:
        self.assertEqual(pp.select_station_name(["PILOT #1", "PILOT TRAVEL CENTER #1"]), "PILOT TRAVEL CENTER #1")
        # Equal length: 'PILOT B' > 'PILOT A'
        self.assertEqual(pp.select_station_name(["PILOT A", "PILOT B"]), "PILOT B")

        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [
                ["1", "ALPHA", "I-10", "Mesa", "AZ", "930", "3.50"],
                ["1", "OMEGA", "I-10", "Mesa", "AZ", "930", "3.60"],
                ["2", "SHORT", "I-10", "Mesa", "AZ", "930", "3.50"],
                ["2", "MUCH LONGER NAME", "I-10", "Mesa", "AZ", "930", "3.60"],
            ],
        )
        pp.run_preprocessing(self.input_csv, self.output_dir)
        rows = {
            r["OPIS Truckstop ID"]: r["Truckstop Name"]
            for r in _read_csv_dicts(self.output_dir / "unresolved_stations.csv")
        }
        self.assertEqual(rows["1"], "OMEGA")
        self.assertEqual(rows["2"], "MUCH LONGER NAME")

    def test_19_min_positive_price_and_20_invalid_non_positive_prices(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [
                # Has invalid, zero, negative, and two positive prices -> select 3.15
                ["1", "Mixed Prices", "I-10", "Tucson", "AZ", "980", "N/A"],
                ["1", "Mixed Prices", "I-10", "Tucson", "AZ", "980", "0"],
                ["1", "Mixed Prices", "I-10", "Tucson", "AZ", "980", "-2.50"],
                ["1", "Mixed Prices", "I-10", "Tucson", "AZ", "980", "3.45"],
                ["1", "Mixed Prices", "I-10", "Tucson", "AZ", "980", "3.15"],
                # No valid positive price at all -> unresolved missing_or_invalid_price
                ["2", "Bad Price Only", "I-10", "Yuma", "AZ", "900", "-1.0"],
                ["3", "Blank Price", "I-10", "Yuma", "AZ", "900", ""],
            ],
        )
        _write_csv_fixture(
            self.enrichment_csv,
            ENRICHMENT_HEADERS,
            [
                ["1", "32.2226", "-110.9747", "poi", "rooftop", "high", "ok"],
                ["2", "32.6927", "-114.6277", "poi", "rooftop", "high", "ok"],
                ["3", "32.6927", "-114.6277", "poi", "rooftop", "high", "ok"],
            ],
        )
        report = pp.run_preprocessing(self.input_csv, self.output_dir, self.enrichment_csv)
        self.assertEqual(report["source_audit"]["invalid_price_count"], 2)
        self.assertEqual(report["source_audit"]["non_positive_price_count"], 3)

        clean = _read_csv_dicts(self.output_dir / "fuel_stations_clean.csv")
        self.assertEqual(len(clean), 1)
        self.assertEqual(clean[0]["OPIS Truckstop ID"], "1")
        self.assertEqual(float(clean[0]["Retail Price"]), 3.15)

        unresolved = _read_csv_dicts(self.output_dir / "unresolved_stations.csv")
        self.assertEqual(len(unresolved), 2)
        self.assertTrue(all(r["Unresolved_Reason"] == "missing_or_invalid_price" for r in unresolved))
        self.assertEqual(report["coordinate_enrichment"]["unresolved_missing_or_invalid_price_count"], 2)

    def test_21_missing_enrichment_fallback_and_missing_file_error(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [["1", "Stop 1", "I-10", "Tucson", "AZ", "980", "3.20"]],
        )
        report = pp.run_preprocessing(self.input_csv, self.output_dir, enrichment_path=None)
        clean = _read_csv_dicts(self.output_dir / "fuel_stations_clean.csv")
        unresolved = _read_csv_dicts(self.output_dir / "unresolved_stations.csv")
        self.assertEqual(len(clean), 0)
        self.assertEqual(len(unresolved), 1)
        self.assertEqual(unresolved[0]["Unresolved_Reason"], "missing_enrichment")
        self.assertFalse(report["coordinate_enrichment"]["enrichment_file_supplied"])

        with self.assertRaises(FileNotFoundError):
            pp.run_preprocessing(self.input_csv, self.output_dir, self.tmp / "nonexistent.csv")

    def test_22_missing_matching_enrichment_record(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [
                ["1", "Matched", "I-10", "Tucson", "AZ", "980", "3.20"],
                ["2", "Unmatched", "I-10", "Phoenix", "AZ", "930", "3.30"],
            ],
        )
        _write_csv_fixture(
            self.enrichment_csv,
            ENRICHMENT_HEADERS,
            [["1", "32.2226", "-110.9747", "poi", "rooftop", "high", "verified"]],
        )
        report = pp.run_preprocessing(self.input_csv, self.output_dir, self.enrichment_csv)
        unresolved = _read_csv_dicts(self.output_dir / "unresolved_stations.csv")
        self.assertEqual(len(unresolved), 1)
        self.assertEqual(unresolved[0]["OPIS Truckstop ID"], "2")
        self.assertEqual(unresolved[0]["Unresolved_Reason"], "missing_coordinates")
        self.assertEqual(report["coordinate_enrichment"]["unresolved_missing_coordinates_count"], 1)

    def test_23_duplicate_enrichment_id_quarantined(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [["1", "Dup Enrich", "I-10", "Tucson", "AZ", "980", "3.20"]],
        )
        _write_csv_fixture(
            self.enrichment_csv,
            ENRICHMENT_HEADERS,
            [
                ["1", "32.2226", "-110.9747", "poi", "rooftop", "high", "first"],
                ["1", "32.3000", "-111.0000", "poi", "rooftop", "high", "second"],
            ],
        )
        report = pp.run_preprocessing(self.input_csv, self.output_dir, self.enrichment_csv)
        clean = _read_csv_dicts(self.output_dir / "fuel_stations_clean.csv")
        unresolved = _read_csv_dicts(self.output_dir / "unresolved_stations.csv")
        self.assertEqual(len(clean), 0)
        self.assertEqual(len(unresolved), 1)
        self.assertEqual(unresolved[0]["Unresolved_Reason"], "duplicate_enrichment_id")
        self.assertEqual(report["coordinate_enrichment"]["duplicate_enrichment_id_count"], 1)

    def test_24_to_29_coordinate_validation_and_provenance(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [
                ["1", "Bad Lat Text", "I-10", "Tucson", "AZ", "980", "3.20"],
                ["2", "Bad Lon Text", "I-10", "Tucson", "AZ", "980", "3.20"],
                ["3", "Lat Out Of Global", "I-10", "Tucson", "AZ", "980", "3.20"],
                ["4", "Lon Out Of Global", "I-10", "Tucson", "AZ", "980", "3.20"],
                ["5", "Alaska Non-CONUS", "AK-1", "Anchorage", "AK", "10", "4.20"],
                ["6", "Hawaii Non-CONUS", "H-1", "Honolulu", "HI", "10", "4.50"],
                ["7", "Blank Coords", "I-10", "Tucson", "AZ", "980", "3.20"],
                ["8", "Valid CONUS", "I-10", "Tucson", "AZ", "980", "3.20"],
                ["9", "Valid CONUS Boundary", "US-1", "Key West", "FL", "95", "3.80"],
            ],
        )
        _write_csv_fixture(
            self.enrichment_csv,
            ENRICHMENT_HEADERS,
            [
                ["1", "abc", "-110.9", "src1", "p1", "c1", "n1"],
                ["2", "32.2", "xyz", "src2", "p2", "c2", "n2"],
                ["3", "91.0", "-110.9", "src3", "p3", "c3", "n3"],
                ["4", "32.2", "-181.0", "src4", "p4", "c4", "n4"],
                ["5", "61.2181", "-149.9003", "src5", "p5", "c5", "anchorage"],
                ["6", "21.3069", "-157.8583", "src6", "p6", "c6", "honolulu"],
                ["7", "", "-110.9", "src7", "p7", "c7", "blank"],
                ["8", "32.2226", "-110.9747", "curated_poi", "exit_junction", "0.95", "verified_ok"],
                ["9", "24.396308", "-81.7800", "curated_poi", "rooftop", "1.0", "boundary_ok"],
            ],
        )
        report = pp.run_preprocessing(self.input_csv, self.output_dir, self.enrichment_csv)
        clean = _read_csv_dicts(self.output_dir / "fuel_stations_clean.csv")
        unresolved = {
            r["OPIS Truckstop ID"]: r["Unresolved_Reason"]
            for r in _read_csv_dicts(self.output_dir / "unresolved_stations.csv")
        }

        self.assertEqual(unresolved["1"], "invalid_latitude")
        self.assertEqual(unresolved["2"], "invalid_longitude")
        self.assertEqual(unresolved["3"], "invalid_latitude")
        self.assertEqual(unresolved["4"], "invalid_longitude")
        self.assertEqual(unresolved["5"], "unsupported_region")
        self.assertEqual(unresolved["6"], "unsupported_region")
        self.assertEqual(unresolved["7"], "missing_coordinates")

        self.assertEqual([r["OPIS Truckstop ID"] for r in clean], ["8", "9"])
        self.assertEqual(clean[0]["Geocode_Source"], "curated_poi")
        self.assertEqual(clean[0]["Geocode_Precision"], "exit_junction")
        self.assertEqual(clean[0]["Geocode_Confidence"], "0.95")
        self.assertEqual(clean[0]["Geocode_Notes"], "verified_ok")

        enrich_rep = report["coordinate_enrichment"]
        self.assertEqual(enrich_rep["accepted_coordinate_station_count"], 2)
        self.assertEqual(enrich_rep["unresolved_station_count"], 7)
        self.assertEqual(enrich_rep["unresolved_invalid_coordinate_count"], 4)
        self.assertEqual(enrich_rep["unresolved_unsupported_region_count"], 2)
        self.assertEqual(enrich_rep["unresolved_missing_coordinates_count"], 1)

    def test_30_reconciliation_passes_and_detects_mismatch(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [
                ["1", "S1", "I-10", "El Paso", "TX", "640", "3.10"],
                ["2", "S2", "I-10", "El Paso", "TX", "640", "3.20"],
            ],
        )
        report = pp.run_preprocessing(self.input_csv, self.output_dir)
        pp.validate_output_reconciliation(report)

        broken = json.loads(json.dumps(report))
        broken["coordinate_enrichment"]["unresolved_station_count"] = 999
        with self.assertRaises(ValueError):
            pp.validate_output_reconciliation(broken)

    def test_31_determinism_and_32_valid_json_report(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [
                ["20", "Station B", "I-10", "El Paso", "TX", "640", "3.50"],
                ["5", "Station A", "I-40", "Tucson", "AZ", "980", "3.10"],
                ["100", "Station C", "I-80", "Reno", "NV", "966", "3.90"],
            ],
        )
        _write_csv_fixture(
            self.enrichment_csv,
            ENRICHMENT_HEADERS,
            [
                ["20", "31.76", "-106.48", "poi", "rooftop", "high", "ok"],
                ["5", "32.22", "-110.97", "poi", "rooftop", "high", "ok"],
            ],
        )

        out1 = self.tmp / "run1"
        out2 = self.tmp / "run2"
        pp.run_preprocessing(self.input_csv, out1, self.enrichment_csv)
        pp.run_preprocessing(self.input_csv, out2, self.enrichment_csv)

        self.assertEqual(
            (out1 / "fuel_stations_clean.csv").read_bytes(),
            (out2 / "fuel_stations_clean.csv").read_bytes(),
        )
        self.assertEqual(
            (out1 / "unresolved_stations.csv").read_bytes(),
            (out2 / "unresolved_stations.csv").read_bytes(),
        )

        r1 = json.loads((out1 / "data_quality_report.json").read_text(encoding="utf-8"))
        r2 = json.loads((out2 / "data_quality_report.json").read_text(encoding="utf-8"))
        r1["processing_info"].pop("processing_timestamp")
        r2["processing_info"].pop("processing_timestamp")
        self.assertEqual(r1, r2)

        for key in (
            "source_audit",
            "geographic_classification",
            "us_deduplication",
            "coordinate_enrichment",
            "output_reconciliation",
            "processing_info",
        ):
            self.assertIn(key, r1)

    def test_33_invalid_opis_ids_nan_coordinates_and_cli_success(self) -> None:
        _write_csv_fixture(
            self.input_csv,
            SOURCE_HEADERS,
            [
                ["", "Blank ID", "I-10", "Houston", "TX", "100", "3.10"],
                ["ABC", "Non-digit ID", "I-10", "Houston", "TX", "100", "3.10"],
                ["10", "Valid Station", "I-10", "El Paso", "TX", "640", "3.15"],
                ["11", "NaN Coord Station", "I-10", "El Paso", "TX", "640", "3.15"],
            ],
        )
        _write_csv_fixture(
            self.enrichment_csv,
            ENRICHMENT_HEADERS,
            [
                ["10", "31.7619", "-106.4850", "poi", "rooftop", "high", "ok"],
                ["11", "nan", "-106.4850", "poi", "rooftop", "high", "nan_lat"],
            ],
        )
        with contextlib.redirect_stdout(io.StringIO()):
            exit_code = pp.main(
                [
                    "--input",
                    str(self.input_csv),
                    "--enrichment",
                    str(self.enrichment_csv),
                    "--output-dir",
                    str(self.output_dir),
                ]
            )
        self.assertEqual(exit_code, 0)
        report = json.loads((self.output_dir / "data_quality_report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["source_audit"]["invalid_opis_id_count"], 2)
        self.assertEqual(report["us_deduplication"]["us_invalid_opis_rows_excluded"], 2)
        self.assertEqual(report["coordinate_enrichment"]["accepted_coordinate_station_count"], 1)
        self.assertEqual(report["coordinate_enrichment"]["unresolved_invalid_latitude_count"], 1)


if __name__ == "__main__":
    unittest.main()
