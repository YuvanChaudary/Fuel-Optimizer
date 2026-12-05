"""Offline preprocessing pipeline for Spotter Fuel Optimizer (Milestone 1).

Reads the raw OPIS truckstop CSV, audits data quality, excludes Canadian
provinces, validates identity consistency within each OPIS Truckstop ID,
deduplicates deterministically, optionally joins verified coordinate
enrichment, validates CONUS bounding-box limits, writes clean/unresolved/
conflict CSVs, and emits a reconciled JSON data-quality report.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_VERSION = "1.0.0-milestone1"

REQUIRED_SOURCE_COLUMNS: tuple[str, ...] = (
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Rack ID",
    "Retail Price",
)

REQUIRED_ENRICHMENT_COLUMNS: tuple[str, ...] = (
    "OPIS Truckstop ID",
    "Latitude",
    "Longitude",
    "Geocode_Source",
    "Geocode_Precision",
    "Geocode_Confidence",
    "Geocode_Notes",
)

PROVENANCE_COLUMNS: tuple[str, ...] = (
    "Latitude",
    "Longitude",
    "Geocode_Source",
    "Geocode_Precision",
    "Geocode_Confidence",
    "Geocode_Notes",
)

CLEAN_OUTPUT_COLUMNS: tuple[str, ...] = REQUIRED_SOURCE_COLUMNS + PROVENANCE_COLUMNS
UNRESOLVED_OUTPUT_COLUMNS: tuple[str, ...] = CLEAN_OUTPUT_COLUMNS + ("Unresolved_Reason",)
CONFLICT_OUTPUT_COLUMNS: tuple[str, ...] = (
    "OPIS Truckstop ID",
    "Conflicting_Fields",
    "Row_Count",
    "Addresses",
    "Cities",
    "States",
    "Rack_IDs",
)
UNEXPECTED_STATE_OUTPUT_COLUMNS: tuple[str, ...] = REQUIRED_SOURCE_COLUMNS

CANADIAN_PROVINCE_CODES: frozenset[str] = frozenset(
    {"AB", "BC", "MB", "NB", "NS", "ON", "QC", "SK", "YT"}
)

RECOGNIZED_US_STATE_CODES: frozenset[str] = frozenset(
    {
        "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
        "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
        "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
        "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
        "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
        "DC",
    }
)

# Approximate contiguous US (CONUS) geographic bounding box (WGS84 degrees).
# This is a rectangular bounds check only, not a state or land polygon check.
CONUS_MIN_LAT = 24.396308
CONUS_MAX_LAT = 49.384358
CONUS_MIN_LON = -124.848974
CONUS_MAX_LON = -66.885444

GLOBAL_MIN_LAT = -90.0
GLOBAL_MAX_LAT = 90.0
GLOBAL_MIN_LON = -180.0
GLOBAL_MAX_LON = 180.0


def _sort_opis_key(opis_id: str) -> tuple[int, int | str, str]:
    """Return a deterministic sort key ordering numeric OPIS IDs numerically."""
    if opis_id.isdigit():
        return (0, int(opis_id), opis_id)
    return (1, opis_id, opis_id)


def _is_valid_opis_id(opis_id: str) -> bool:
    """Return True if OPIS Truckstop ID is non-empty and purely numeric."""
    return bool(opis_id) and opis_id.isdigit()


def _parse_positive_price(raw_price: str) -> tuple[float | None, str | None]:
    """Parse a retail price string.

    Returns (price_float, error_kind) where error_kind is None when valid,
    'invalid' when non-numeric/non-finite, or 'non_positive' when <= 0.
    """
    if not raw_price:
        return None, "invalid"
    try:
        value = float(raw_price)
    except ValueError:
        return None, "invalid"
    if not math.isfinite(value):
        return None, "invalid"
    if value <= 0.0:
        return None, "non_positive"
    return value, None


def load_source_csv(input_path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Load the raw source CSV file without modifying it."""
    if not input_path.is_file():
        raise FileNotFoundError(f"Source CSV not found: {input_path}")

    with input_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"Source CSV has no header row: {input_path}")
        headers = [col.strip() for col in reader.fieldnames]
        rows: list[dict[str, str]] = []
        for line_number, raw_row in enumerate(reader, start=2):
            if None in raw_row:
                raise ValueError(
                    f"Malformed CSV row at line {line_number}: unexpected extra columns."
                )
            normalized_keys = {
                key.strip(): (value if value is not None else "")
                for key, value in raw_row.items()
                if key is not None
            }
            rows.append(normalized_keys)
    return headers, rows


def validate_source_columns(headers: list[str]) -> None:
    """Ensure all required source CSV columns are present."""
    missing = [col for col in REQUIRED_SOURCE_COLUMNS if col not in headers]
    if missing:
        raise ValueError(
            f"Missing required source columns: {', '.join(missing)}. "
            f"Found columns: {', '.join(headers)}"
        )


def normalize_source_data(
    rows: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Trim whitespace, normalize state codes, and collect raw audit metrics."""
    missing_values_by_column: dict[str, int] = {col: 0 for col in REQUIRED_SOURCE_COLUMNS}
    invalid_opis_id_count = 0
    invalid_price_count = 0
    non_positive_price_count = 0
    placeholder_address_rows: list[dict[str, str]] = []
    mojibake_rows: list[dict[str, str]] = []

    normalized_rows: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        cleaned: dict[str, Any] = {"_source_row": index}
        for col in REQUIRED_SOURCE_COLUMNS:
            val = (row.get(col) or "").strip()
            if col == "State":
                val = val.upper()
            if val == "":
                missing_values_by_column[col] += 1
            cleaned[col] = val

        if not _is_valid_opis_id(cleaned["OPIS Truckstop ID"]):
            invalid_opis_id_count += 1
            cleaned["_valid_opis_id"] = False
        else:
            cleaned["_valid_opis_id"] = True

        parsed_price, price_error = _parse_positive_price(cleaned["Retail Price"])
        cleaned["_parsed_price"] = parsed_price
        cleaned["_price_error"] = price_error
        if price_error == "invalid":
            invalid_price_count += 1
        elif price_error == "non_positive":
            non_positive_price_count += 1

        if cleaned["Address"] in {",", ".", "-", "N/A", "NA"}:
            placeholder_address_rows.append(
                {
                    "opis_id": cleaned["OPIS Truckstop ID"],
                    "name": cleaned["Truckstop Name"],
                    "address": cleaned["Address"],
                    "city": cleaned["City"],
                    "state": cleaned["State"],
                }
            )

        if any("â€" in str(cleaned[col]) for col in REQUIRED_SOURCE_COLUMNS):
            mojibake_rows.append(
                {
                    "opis_id": cleaned["OPIS Truckstop ID"],
                    "name": cleaned["Truckstop Name"],
                    "city": cleaned["City"],
                    "state": cleaned["State"],
                }
            )

        normalized_rows.append(cleaned)

    audit = {
        "raw_total_rows": len(normalized_rows),
        "missing_values_by_column": missing_values_by_column,
        "invalid_opis_id_count": invalid_opis_id_count,
        "invalid_price_count": invalid_price_count,
        "non_positive_price_count": non_positive_price_count,
        "placeholder_address_rows": placeholder_address_rows,
        "mojibake_rows": mojibake_rows,
    }
    return normalized_rows, audit


def classify_geographic_records(
    rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Partition rows into US, Canadian, and unexpected state-code buckets."""
    us_rows: list[dict[str, Any]] = []
    canadian_rows: list[dict[str, Any]] = []
    unexpected_rows: list[dict[str, Any]] = []

    for row in rows:
        state = row["State"]
        if state in CANADIAN_PROVINCE_CODES:
            canadian_rows.append(row)
        elif state in RECOGNIZED_US_STATE_CODES:
            us_rows.append(row)
        else:
            unexpected_rows.append(row)

    return us_rows, canadian_rows, unexpected_rows


def calculate_duplicate_metrics(
    normalized_rows: list[dict[str, Any]],
    us_rows: list[dict[str, Any]],
) -> dict[str, int]:
    """Calculate raw and US duplicate metrics cleanly without ambiguity."""
    raw_valid_rows = [r for r in normalized_rows if r["_valid_opis_id"]]
    raw_unique_ids = {r["OPIS Truckstop ID"] for r in raw_valid_rows}

    us_valid_rows = [r for r in us_rows if r["_valid_opis_id"]]
    us_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in us_valid_rows:
        us_groups[row["OPIS Truckstop ID"]].append(row)

    us_dup_groups = {oid: grp for oid, grp in us_groups.items() if len(grp) > 1}
    us_rows_in_dup_groups = sum(len(grp) for grp in us_dup_groups.values())

    return {
        "raw_valid_id_rows": len(raw_valid_rows),
        "raw_unique_opis_ids": len(raw_unique_ids),
        "raw_duplicate_excess_rows": len(raw_valid_rows) - len(raw_unique_ids),
        "us_total_rows_before_deduplication": len(us_rows),
        "us_valid_id_rows_before_deduplication": len(us_valid_rows),
        "us_unique_opis_ids": len(us_groups),
        "us_duplicate_excess_rows": len(us_valid_rows) - len(us_groups),
        "us_duplicate_id_groups": len(us_dup_groups),
        "us_rows_belonging_to_duplicate_ids": us_rows_in_dup_groups,
    }


def validate_station_identity(group_rows: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    """Verify Address, City, State, and Rack ID are identical within an OPIS ID group."""
    identity_fields = ("Address", "City", "State", "Rack ID")
    conflicting_fields: list[str] = []
    for field in identity_fields:
        distinct = {row[field] for row in group_rows}
        if len(distinct) > 1:
            conflicting_fields.append(field)
    return len(conflicting_fields) == 0, conflicting_fields


def select_station_name(names: list[str]) -> str:
    """Select station name deterministically via max((len(name), name))."""
    non_empty = [name for name in names if name]
    if not non_empty:
        return ""
    return max(non_empty, key=lambda name: (len(name), name))


def select_station_price(group_rows: list[dict[str, Any]]) -> float | None:
    """Select the minimum valid positive retail price from an OPIS ID group."""
    valid_prices = [
        row["_parsed_price"]
        for row in group_rows
        if row["_parsed_price"] is not None
    ]
    if not valid_prices:
        return None
    return min(valid_prices)


def deduplicate_stations(
    us_rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Deduplicate valid US records by OPIS Truckstop ID and separate conflicts."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    us_invalid_opis_rows: list[dict[str, Any]] = []
    for row in us_rows:
        if not row["_valid_opis_id"]:
            us_invalid_opis_rows.append(row)
            continue
        groups[row["OPIS Truckstop ID"]].append(row)

    deduplicated: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    conflict_rows_count = 0
    multi_name_groups = 0
    multi_price_groups = 0

    for opis_id in sorted(groups.keys(), key=_sort_opis_key):
        group_rows = groups[opis_id]
        is_consistent, conflicting_fields = validate_station_identity(group_rows)
        if not is_consistent:
            conflict_rows_count += len(group_rows)
            conflicts.append(
                {
                    "OPIS Truckstop ID": opis_id,
                    "Conflicting_Fields": "; ".join(conflicting_fields),
                    "Row_Count": str(len(group_rows)),
                    "Addresses": " | ".join(sorted({r["Address"] for r in group_rows})),
                    "Cities": " | ".join(sorted({r["City"] for r in group_rows})),
                    "States": " | ".join(sorted({r["State"] for r in group_rows})),
                    "Rack_IDs": " | ".join(sorted({r["Rack ID"] for r in group_rows})),
                }
            )
            continue

        names = [r["Truckstop Name"] for r in group_rows]
        if len({n for n in names if n}) > 1:
            multi_name_groups += 1

        distinct_prices = {
            r["_parsed_price"] for r in group_rows if r["_parsed_price"] is not None
        }
        if len(distinct_prices) > 1:
            multi_price_groups += 1

        selected_name = select_station_name(names)
        selected_price = select_station_price(group_rows)

        base = group_rows[0]
        deduplicated.append(
            {
                "OPIS Truckstop ID": opis_id,
                "Truckstop Name": selected_name,
                "Address": base["Address"],
                "City": base["City"],
                "State": base["State"],
                "Rack ID": base["Rack ID"],
                "Retail Price": "" if selected_price is None else f"{selected_price}",
                "_selected_price": selected_price,
            }
        )

    stats = {
        "identity_conflict_groups": len(conflicts),
        "identity_conflict_rows": conflict_rows_count,
        "deduplicated_us_station_count": len(deduplicated),
        "us_invalid_opis_rows_count": len(us_invalid_opis_rows),
        "us_groups_with_multiple_names": multi_name_groups,
        "us_groups_with_multiple_prices": multi_price_groups,
    }
    return deduplicated, conflicts, stats


def load_coordinate_enrichment(enrichment_path: Path) -> list[dict[str, str]]:
    """Load optional verified coordinate enrichment CSV."""
    if not enrichment_path.is_file():
        raise FileNotFoundError(f"Enrichment CSV not found: {enrichment_path}")

    with enrichment_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"Enrichment CSV has no header row: {enrichment_path}")
        headers = [col.strip() for col in reader.fieldnames]
        missing = [col for col in REQUIRED_ENRICHMENT_COLUMNS if col not in headers]
        if missing:
            raise ValueError(
                f"Missing required enrichment columns: {', '.join(missing)}. "
                f"Found columns: {', '.join(headers)}"
            )

        records: list[dict[str, str]] = []
        for line_number, raw_row in enumerate(reader, start=2):
            if None in raw_row:
                raise ValueError(
                    f"Malformed enrichment CSV row at line {line_number}: extra columns."
                )
            cleaned = {
                col: (raw_row.get(col) or "").strip()
                for col in REQUIRED_ENRICHMENT_COLUMNS
            }
            records.append(cleaned)
    return records


def validate_enrichment_records(
    records: list[dict[str, str]],
) -> tuple[dict[str, dict[str, str]], set[str], dict[str, Any]]:
    """Index enrichment records by OPIS Truckstop ID and detect duplicate IDs.

    Duplicate enrichment IDs are quarantined rather than arbitrarily resolved.
    """
    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    blank_id_count = 0
    for rec in records:
        opis_id = rec["OPIS Truckstop ID"]
        if not opis_id:
            blank_id_count += 1
            continue
        grouped[opis_id].append(rec)

    valid_index: dict[str, dict[str, str]] = {}
    duplicate_ids: set[str] = set()
    for opis_id, group in grouped.items():
        if len(group) > 1:
            duplicate_ids.add(opis_id)
        else:
            valid_index[opis_id] = group[0]

    stats = {
        "enrichment_records_count": len(records),
        "duplicate_enrichment_id_count": len(duplicate_ids),
        "duplicate_enrichment_ids": sorted(duplicate_ids, key=_sort_opis_key),
        "blank_enrichment_id_count": blank_id_count,
    }
    return valid_index, duplicate_ids, stats


def validate_coordinates(
    raw_lat: str,
    raw_lon: str,
) -> tuple[bool, float | None, float | None, str | None]:
    """Validate latitude/longitude format, global ranges, and CONUS bounds."""
    if not raw_lat or not raw_lon:
        return False, None, None, "missing_coordinates"

    try:
        lat = float(raw_lat)
    except ValueError:
        return False, None, None, "invalid_latitude"
    if not math.isfinite(lat) or not (GLOBAL_MIN_LAT <= lat <= GLOBAL_MAX_LAT):
        return False, None, None, "invalid_latitude"

    try:
        lon = float(raw_lon)
    except ValueError:
        return False, None, None, "invalid_longitude"
    if not math.isfinite(lon) or not (GLOBAL_MIN_LON <= lon <= GLOBAL_MAX_LON):
        return False, None, None, "invalid_longitude"

    if not (
        CONUS_MIN_LAT <= lat <= CONUS_MAX_LAT
        and CONUS_MIN_LON <= lon <= CONUS_MAX_LON
    ):
        return False, lat, lon, "unsupported_region"

    return True, lat, lon, None


def build_clean_and_unresolved_outputs(
    deduplicated_stations: list[dict[str, Any]],
    enrichment_supplied: bool,
    enrichment_index: dict[str, dict[str, str]],
    duplicate_enrichment_ids: set[str],
) -> tuple[list[dict[str, str]], list[dict[str, str]], dict[str, int]]:
    """Classify each deduplicated US station into accepted clean or unresolved."""
    clean_rows: list[dict[str, str]] = []
    unresolved_rows: list[dict[str, str]] = []

    reason_counts: Counter[str] = Counter()

    for station in deduplicated_stations:
        opis_id = station["OPIS Truckstop ID"]
        base_fields = {
            "OPIS Truckstop ID": opis_id,
            "Truckstop Name": station["Truckstop Name"],
            "Address": station["Address"],
            "City": station["City"],
            "State": station["State"],
            "Rack ID": station["Rack ID"],
            "Retail Price": station["Retail Price"],
        }
        empty_provenance = {col: "" for col in PROVENANCE_COLUMNS}

        if station["_selected_price"] is None:
            reason = "missing_or_invalid_price"
            reason_counts[reason] += 1
            unresolved_rows.append({**base_fields, **empty_provenance, "Unresolved_Reason": reason})
            continue

        if not enrichment_supplied:
            reason = "missing_enrichment"
            reason_counts[reason] += 1
            unresolved_rows.append({**base_fields, **empty_provenance, "Unresolved_Reason": reason})
            continue

        if opis_id in duplicate_enrichment_ids:
            reason = "duplicate_enrichment_id"
            reason_counts[reason] += 1
            unresolved_rows.append({**base_fields, **empty_provenance, "Unresolved_Reason": reason})
            continue

        enrichment = enrichment_index.get(opis_id)
        if enrichment is None:
            reason = "missing_coordinates"
            reason_counts[reason] += 1
            unresolved_rows.append({**base_fields, **empty_provenance, "Unresolved_Reason": reason})
            continue

        provenance = {col: enrichment[col] for col in PROVENANCE_COLUMNS}
        is_valid, lat, lon, error_reason = validate_coordinates(
            enrichment["Latitude"], enrichment["Longitude"]
        )
        if not is_valid:
            assert error_reason is not None
            reason_counts[error_reason] += 1
            unresolved_rows.append({**base_fields, **provenance, "Unresolved_Reason": error_reason})
            continue

        assert lat is not None and lon is not None
        provenance["Latitude"] = f"{lat}"
        provenance["Longitude"] = f"{lon}"
        clean_rows.append({**base_fields, **provenance})

    invalid_coord_count = (
        reason_counts["invalid_latitude"] + reason_counts["invalid_longitude"]
    )
    enrichment_counts = {
        "accepted_coordinate_station_count": len(clean_rows),
        "unresolved_station_count": len(unresolved_rows),
        "unresolved_missing_enrichment_count": reason_counts["missing_enrichment"],
        "unresolved_missing_coordinates_count": reason_counts["missing_coordinates"],
        "unresolved_invalid_coordinate_count": invalid_coord_count,
        "unresolved_invalid_latitude_count": reason_counts["invalid_latitude"],
        "unresolved_invalid_longitude_count": reason_counts["invalid_longitude"],
        "unresolved_unsupported_region_count": reason_counts["unsupported_region"],
        "unresolved_missing_or_invalid_price_count": reason_counts["missing_or_invalid_price"],
        "unresolved_duplicate_enrichment_count": reason_counts["duplicate_enrichment_id"],
    }
    return clean_rows, unresolved_rows, enrichment_counts


def build_quality_report(
    input_path: Path,
    source_audit: dict[str, Any],
    dup_metrics: dict[str, int],
    canadian_rows: list[dict[str, Any]],
    unexpected_rows: list[dict[str, Any]],
    dedup_stats: dict[str, Any],
    enrichment_supplied: bool,
    enrichment_stats: dict[str, Any],
    enrichment_counts: dict[str, int],
    output_counts: dict[str, int],
) -> dict[str, Any]:
    """Assemble the complete, reconciled JSON data-quality report."""
    unexpected_codes = sorted({r["State"] for r in unexpected_rows})
    canadian_unique_ids = len(
        {r["OPIS Truckstop ID"] for r in canadian_rows if r["_valid_opis_id"]}
    )

    warnings: list[str] = []
    if not enrichment_supplied:
        warnings.append(
            "No coordinate enrichment file was supplied; all eligible deduplicated "
            "US stations were written to unresolved_stations.csv with reason 'missing_enrichment'."
        )
    if source_audit["invalid_opis_id_count"] > 0:
        warnings.append(
            f"Detected {source_audit['invalid_opis_id_count']} row(s) with invalid or blank OPIS Truckstop ID."
        )
    if source_audit["invalid_price_count"] > 0 or source_audit["non_positive_price_count"] > 0:
        warnings.append(
            f"Detected {source_audit['invalid_price_count']} invalid price row(s) and "
            f"{source_audit['non_positive_price_count']} non-positive price row(s)."
        )
    if unexpected_rows:
        warnings.append(
            f"Detected {len(unexpected_rows)} row(s) with unexpected/unclassified state codes: "
            f"{', '.join(code or '<BLANK>' for code in unexpected_codes)}."
        )
    if dedup_stats["identity_conflict_groups"] > 0:
        warnings.append(
            f"Excluded {dedup_stats['identity_conflict_groups']} OPIS ID group(s) "
            f"({dedup_stats['identity_conflict_rows']} rows) due to identity-field conflicts."
        )
    if enrichment_stats["duplicate_enrichment_id_count"] > 0:
        warnings.append(
            f"Quarantined {enrichment_stats['duplicate_enrichment_id_count']} OPIS ID(s) with "
            "duplicate records in the enrichment CSV."
        )
    if source_audit["placeholder_address_rows"]:
        warnings.append(
            f"Detected {len(source_audit['placeholder_address_rows'])} row(s) with placeholder "
            "punctuation-only Address (e.g. ','): "
            + ", ".join(r["opis_id"] for r in source_audit["placeholder_address_rows"][:10])
        )
    if source_audit["mojibake_rows"]:
        warnings.append(
            f"Detected {len(source_audit['mojibake_rows'])} row(s) with encoding mojibake in text fields: "
            + ", ".join(r["opis_id"] for r in source_audit["mojibake_rows"][:10])
        )

    price_eligible_count = (
        dedup_stats["deduplicated_us_station_count"]
        - enrichment_counts["unresolved_missing_or_invalid_price_count"]
    )

    return {
        "source_audit": {
            "raw_total_rows": source_audit["raw_total_rows"],
            "raw_valid_id_rows": dup_metrics["raw_valid_id_rows"],
            "raw_unique_opis_ids": dup_metrics["raw_unique_opis_ids"],
            "raw_duplicate_excess_rows": dup_metrics["raw_duplicate_excess_rows"],
            "missing_values_by_column": source_audit["missing_values_by_column"],
            "invalid_opis_id_count": source_audit["invalid_opis_id_count"],
            "invalid_price_count": source_audit["invalid_price_count"],
            "non_positive_price_count": source_audit["non_positive_price_count"],
            "placeholder_address_count": len(source_audit["placeholder_address_rows"]),
            "mojibake_row_count": len(source_audit["mojibake_rows"]),
        },
        "geographic_classification": {
            "canadian_rows_excluded": len(canadian_rows),
            "canadian_unique_opis_ids": canadian_unique_ids,
            "us_total_rows_before_deduplication": dup_metrics["us_total_rows_before_deduplication"],
            "unexpected_state_rows": len(unexpected_rows),
            "unexpected_state_codes": unexpected_codes,
        },
        "us_deduplication": {
            "us_unique_opis_ids": dup_metrics["us_unique_opis_ids"],
            "us_duplicate_excess_rows": dup_metrics["us_duplicate_excess_rows"],
            "us_duplicate_id_groups": dup_metrics["us_duplicate_id_groups"],
            "us_rows_belonging_to_duplicate_ids": dup_metrics["us_rows_belonging_to_duplicate_ids"],
            "us_invalid_opis_rows_excluded": dedup_stats["us_invalid_opis_rows_count"],
            "us_groups_with_multiple_names": dedup_stats["us_groups_with_multiple_names"],
            "us_groups_with_multiple_prices": dedup_stats["us_groups_with_multiple_prices"],
            "identity_conflict_groups": dedup_stats["identity_conflict_groups"],
            "identity_conflict_rows": dedup_stats["identity_conflict_rows"],
            "deduplicated_us_station_count": dedup_stats["deduplicated_us_station_count"],
            "price_eligible_us_station_count": price_eligible_count,
        },
        "coordinate_enrichment": {
            "enrichment_file_supplied": enrichment_supplied,
            "enrichment_records_count": enrichment_stats["enrichment_records_count"],
            "duplicate_enrichment_id_count": enrichment_stats["duplicate_enrichment_id_count"],
            "duplicate_enrichment_ids": enrichment_stats["duplicate_enrichment_ids"],
            "accepted_coordinate_station_count": enrichment_counts["accepted_coordinate_station_count"],
            "unresolved_station_count": enrichment_counts["unresolved_station_count"],
            "unresolved_missing_enrichment_count": enrichment_counts["unresolved_missing_enrichment_count"],
            "unresolved_missing_coordinates_count": enrichment_counts["unresolved_missing_coordinates_count"],
            "unresolved_invalid_coordinate_count": enrichment_counts["unresolved_invalid_coordinate_count"],
            "unresolved_invalid_latitude_count": enrichment_counts["unresolved_invalid_latitude_count"],
            "unresolved_invalid_longitude_count": enrichment_counts["unresolved_invalid_longitude_count"],
            "unresolved_unsupported_region_count": enrichment_counts["unresolved_unsupported_region_count"],
            "unresolved_missing_or_invalid_price_count": enrichment_counts["unresolved_missing_or_invalid_price_count"],
            "unresolved_duplicate_enrichment_count": enrichment_counts["unresolved_duplicate_enrichment_count"],
        },
        "output_reconciliation": {
            "clean_output_rows": output_counts["clean_output_rows"],
            "unresolved_output_rows": output_counts["unresolved_output_rows"],
            "conflicting_output_rows": output_counts["conflicting_output_rows"],
            "unexpected_state_output_rows": output_counts["unexpected_state_output_rows"],
        },
        "processing_info": {
            "input_file_name": input_path.name,
            "processing_timestamp": datetime.now(timezone.utc).isoformat(),
            "script_version": SCRIPT_VERSION,
            "deduplication_rules": (
                "Group recognized US records by OPIS Truckstop ID; verify consistency of "
                "Address, City, State, and Rack ID (exclude conflicting ID groups entirely); "
                "raw_duplicate_excess_rows = raw_valid_id_rows - raw_unique_opis_ids."
            ),
            "price_selection_rule": (
                "Select minimum valid positive Retail Price per non-conflicting OPIS Truckstop ID; "
                "stations without a valid positive price are placed in unresolved_stations.csv "
                "with reason 'missing_or_invalid_price'. No timestamp exists; optimistic snapshot."
            ),
            "name_selection_rule": "max(names, key=lambda name: (len(name), name))",
            "coordinate_validation_method": (
                "Finite numeric Latitude in [-90, 90], Longitude in [-180, 180], and rectangular "
                "CONUS bounding-box check (not an exact US land or state-polygon boundary check)."
            ),
            "conus_bounding_box": {
                "min_lat": CONUS_MIN_LAT,
                "max_lat": CONUS_MAX_LAT,
                "min_lon": CONUS_MIN_LON,
                "max_lon": CONUS_MAX_LON,
            },
            "warnings": warnings,
        },
    }


def validate_output_reconciliation(report: dict[str, Any]) -> None:
    """Assert strict count conservation across audit, deduplication, and output artifacts."""
    audit = report["source_audit"]
    geo = report["geographic_classification"]
    dedup = report["us_deduplication"]
    enrich = report["coordinate_enrichment"]
    out = report["output_reconciliation"]

    raw_partition = (
        geo["canadian_rows_excluded"]
        + geo["us_total_rows_before_deduplication"]
        + geo["unexpected_state_rows"]
    )
    if raw_partition != audit["raw_total_rows"]:
        raise ValueError(
            f"Geographic partition mismatch: {raw_partition} != {audit['raw_total_rows']}"
        )

    if (
        dedup["us_unique_opis_ids"] - dedup["identity_conflict_groups"]
        != dedup["deduplicated_us_station_count"]
    ):
        raise ValueError(
            "Deduplicated station count mismatch against unique US IDs minus conflict groups."
        )

    if (
        enrich["accepted_coordinate_station_count"] + enrich["unresolved_station_count"]
        != dedup["deduplicated_us_station_count"]
    ):
        raise ValueError(
            "Station reconciliation failed: "
            f"{enrich['accepted_coordinate_station_count']} + {enrich['unresolved_station_count']} "
            f"!= {dedup['deduplicated_us_station_count']}"
        )

    if out["clean_output_rows"] != enrich["accepted_coordinate_station_count"]:
        raise ValueError(
            f"Clean CSV row mismatch: {out['clean_output_rows']} != "
            f"{enrich['accepted_coordinate_station_count']}"
        )

    if out["unresolved_output_rows"] != enrich["unresolved_station_count"]:
        raise ValueError(
            f"Unresolved CSV row mismatch: {out['unresolved_output_rows']} != "
            f"{enrich['unresolved_station_count']}"
        )

    if out["conflicting_output_rows"] != dedup["identity_conflict_groups"]:
        raise ValueError(
            f"Conflicting CSV row mismatch: {out['conflicting_output_rows']} != "
            f"{dedup['identity_conflict_groups']}"
        )


def _write_csv(path: Path, fieldnames: tuple[str, ...], rows: list[dict[str, str]]) -> None:
    """Write rows deterministically to a UTF-8 CSV with LF line endings."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in fieldnames})


def run_preprocessing(
    input_path: Path,
    output_dir: Path,
    enrichment_path: Path | None = None,
) -> dict[str, Any]:
    """Execute the full Milestone 1 preprocessing pipeline and write all outputs."""
    headers, raw_rows = load_source_csv(input_path)
    validate_source_columns(headers)

    normalized_rows, source_audit = normalize_source_data(raw_rows)
    us_rows, canadian_rows, unexpected_rows = classify_geographic_records(normalized_rows)
    dup_metrics = calculate_duplicate_metrics(normalized_rows, us_rows)
    deduplicated, conflicts, dedup_stats = deduplicate_stations(us_rows)

    enrichment_supplied = enrichment_path is not None
    if enrichment_path is not None:
        enrichment_records = load_coordinate_enrichment(enrichment_path)
        enrichment_index, duplicate_enrichment_ids, enrichment_stats = (
            validate_enrichment_records(enrichment_records)
        )
    else:
        enrichment_index = {}
        duplicate_enrichment_ids = set()
        enrichment_stats = {
            "enrichment_records_count": 0,
            "duplicate_enrichment_id_count": 0,
            "duplicate_enrichment_ids": [],
            "blank_enrichment_id_count": 0,
        }

    clean_rows, unresolved_rows, enrichment_counts = build_clean_and_unresolved_outputs(
        deduplicated_stations=deduplicated,
        enrichment_supplied=enrichment_supplied,
        enrichment_index=enrichment_index,
        duplicate_enrichment_ids=duplicate_enrichment_ids,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    clean_path = output_dir / "fuel_stations_clean.csv"
    unresolved_path = output_dir / "unresolved_stations.csv"
    report_path = output_dir / "data_quality_report.json"

    _write_csv(clean_path, CLEAN_OUTPUT_COLUMNS, clean_rows)
    _write_csv(unresolved_path, UNRESOLVED_OUTPUT_COLUMNS, unresolved_rows)

    conflicting_path = output_dir / "conflicting_stations.csv"
    if conflicts:
        _write_csv(conflicting_path, CONFLICT_OUTPUT_COLUMNS, conflicts)
    elif conflicting_path.exists():
        conflicting_path.unlink()

    unexpected_path = output_dir / "unexpected_state_records.csv"
    if unexpected_rows:
        _write_csv(
            unexpected_path,
            UNEXPECTED_STATE_OUTPUT_COLUMNS,
            [{col: str(r[col]) for col in UNEXPECTED_STATE_OUTPUT_COLUMNS} for r in unexpected_rows],
        )
    elif unexpected_path.exists():
        unexpected_path.unlink()

    output_counts = {
        "clean_output_rows": len(clean_rows),
        "unresolved_output_rows": len(unresolved_rows),
        "conflicting_output_rows": len(conflicts),
        "unexpected_state_output_rows": len(unexpected_rows),
    }

    report = build_quality_report(
        input_path=input_path,
        source_audit=source_audit,
        dup_metrics=dup_metrics,
        canadian_rows=canadian_rows,
        unexpected_rows=unexpected_rows,
        dedup_stats=dedup_stats,
        enrichment_supplied=enrichment_supplied,
        enrichment_stats=enrichment_stats,
        enrichment_counts=enrichment_counts,
        output_counts=output_counts,
    )

    validate_output_reconciliation(report)

    with report_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")

    return report


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for station preprocessing."""
    parser = argparse.ArgumentParser(
        description="Audit, clean, deduplicate, and validate fuel station dataset (Milestone 1)."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("data/fuel-prices-for-be-assessment.csv"),
        help="Path to the raw OPIS fuel station CSV.",
    )
    parser.add_argument(
        "--enrichment",
        type=Path,
        default=None,
        help="Optional path to verified coordinate enrichment CSV (e.g. data/station_coordinates_verified.csv).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data"),
        help="Directory to write cleaned outputs and data_quality_report.json.",
    )

    args = parser.parse_args(argv)

    try:
        report = run_preprocessing(
            input_path=args.input,
            output_dir=args.output_dir,
            enrichment_path=args.enrichment,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    audit = report["source_audit"]
    geo = report["geographic_classification"]
    dedup = report["us_deduplication"]
    enrich = report["coordinate_enrichment"]

    print("Spotter Fuel Optimizer — Milestone 1 Preprocessing Summary")
    print(f"  Input file:                        {args.input}")
    print(f"  Raw total rows:                    {audit['raw_total_rows']}")
    print(f"  Raw unique OPIS IDs:               {audit['raw_unique_opis_ids']}")
    print(f"  Raw duplicate excess rows:         {audit['raw_duplicate_excess_rows']}")
    print(f"  Canadian rows excluded:            {geo['canadian_rows_excluded']}")
    print(f"  Unexpected state rows:             {geo['unexpected_state_rows']}")
    print(f"  US rows before deduplication:      {geo['us_total_rows_before_deduplication']}")
    print(f"  Unique US OPIS IDs:                {dedup['us_unique_opis_ids']}")
    print(f"  US duplicate excess rows:          {dedup['us_duplicate_excess_rows']}")
    print(f"  US duplicate ID groups:            {dedup['us_duplicate_id_groups']}")
    print(f"  US rows in duplicate ID groups:    {dedup['us_rows_belonging_to_duplicate_ids']}")
    print(f"  Identity conflict groups / rows:   {dedup['identity_conflict_groups']} / {dedup['identity_conflict_rows']}")
    print(f"  Deduplicated US stations:          {dedup['deduplicated_us_station_count']}")
    print(f"  Enrichment supplied:               {enrich['enrichment_file_supplied']}")
    print(f"  Accepted coordinate stations:      {enrich['accepted_coordinate_station_count']}")
    print(f"  Unresolved stations:               {enrich['unresolved_station_count']}")
    print("  Reconciliation:                    PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
