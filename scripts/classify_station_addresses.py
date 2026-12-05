"""Phase B1: Auditable address classification for the 6,626 deduplicated US fuel stations.

Reads the approved Milestone 1 deduplicated US station output (`data/unresolved_stations.csv`,
or clean + unresolved combined) without modifying the original source CSV, classifies every
station into one of six auditable categories, and writes:
  - data/geocoding_input_census.csv
  - data/geocoding_excluded.csv
  - data/geocoding_address_audit.json
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCE_CSV = PROJECT_ROOT / "data" / "fuel-prices-for-be-assessment.csv"
UNRESOLVED_CSV = PROJECT_ROOT / "data" / "unresolved_stations.csv"
CLEAN_CSV = PROJECT_ROOT / "data" / "fuel_stations_clean.csv"

OUT_ELIGIBLE = PROJECT_ROOT / "data" / "geocoding_input_census.csv"
OUT_EXCLUDED = PROJECT_ROOT / "data" / "geocoding_excluded.csv"
OUT_AUDIT = PROJECT_ROOT / "data" / "geocoding_address_audit.json"

AUDIT_COLUMNS = [
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Classification",
    "Classification_Reason",
]

_PLACEHOLDER_RE = re.compile(r"^[^A-Za-z0-9]*$")
_RELATIVE_OFFSET_RE = re.compile(r"\b\d+\s*(?:MI|MILES?)\s+[NSEW]\w*\s+OF\b|\bMILE\s+(?:WEST|EAST|NORTH|SOUTH)\s+OF\b", re.I)
_EXIT_RE = re.compile(r"\bEXIT\b|\bEX\s*\d", re.I)
_MILEPOST_RE = re.compile(r"\b(?:MM|MILE\s*MARKER|MILEPOST|MILE\s*POST|MP)\s*\d", re.I)
_STANDARD_STREET_RE = re.compile(
    r"^\d+[A-Za-z]?\s+[A-Za-z0-9.\s'-]+\b(?:ST|STREET|RD|ROAD|AVE|AVENUE|BLVD|BOULEVARD|DR|DRIVE|LN|LANE|WAY|CT|COURT|PL|PLACE|PKWY|PARKWAY|HWY|HIGHWAY|PIKE|TRAIL|TRL|CIR|CIRCLE)\b\.?$",
    re.I,
)
_INTERSECTION_RE = re.compile(r"[&/]|\bAND\b|\bAT\b|,\s*(?:I-\d+|US[-\s]|SR[-\s]|ST\s|HWY|CR[-\s])", re.I)
_BARE_ROUTE_RE = re.compile(
    r"^(?:I-\d+|US[-\s]?(?:HWY|BUS)?\s*\d+|SR[-\s/]*[A-Z0-9-]+|ST(?:\s+RT)?\s+\d+[A-Z]?|HWY|HIGHWAY|RT|ROUTE|"
    r"STATE\s+RD|CO\s+RD|COUNTRY\s+ROAD|COUNTY\s+RD|CR[-\s]?[A-Z0-9]+|FM[-\s]?\d+|TX[-\s]?\d+|SH[-\s]?\d+|"
    r"MN-\d+|IL-\d+|M-\d+|BUS-\d+|LOOP\s+\d+|LINCOLN\s+HWY)",
    re.I,
)


def classify_address(raw_address: str) -> tuple[str, str]:
    """Return ``(classification, reason)`` for a single station address."""
    addr = (raw_address or "").strip()

    if not addr or _PLACEHOLDER_RE.match(addr):
        return ("placeholder_address", "Empty or punctuation-only placeholder address.")

    if _RELATIVE_OFFSET_RE.search(addr):
        return (
            "ambiguous_address",
            "Relative distance offset description (not a geocodable street address).",
        )

    if _EXIT_RE.search(addr):
        return (
            "highway_exit_address",
            "Interstate/highway exit reference (not a standard street address for Census batch geocoding).",
        )

    if _MILEPOST_RE.search(addr):
        return (
            "highway_exit_address",
            "Highway mile-marker / milepost reference (not a standard street address for Census batch geocoding).",
        )

    if _STANDARD_STREET_RE.match(addr) and "&" not in addr and "/" not in addr:
        return (
            "standard_street_address",
            "Numbered street address with standard street suffix; eligible for US Census batch geocoding.",
        )

    if re.match(r"^\d+\s+", addr):
        return (
            "ambiguous_address",
            "Starts with a numeric token but uses a nonstandard route/street designation.",
        )

    if _INTERSECTION_RE.search(addr):
        return (
            "ambiguous_address",
            "Highway or road intersection without a street number (junction-level reference only).",
        )

    if _BARE_ROUTE_RE.match(addr):
        return (
            "incomplete_address",
            "Bare highway, state route, or road name with no street number, exit, or cross-street.",
        )

    return ("other", "Unclassified non-standard location string without street number.")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    source_sha256 = _sha256_file(SOURCE_CSV)

    stations: list[dict[str, str]] = []
    for path in (CLEAN_CSV, UNRESOLVED_CSV):
        if path.exists():
            with path.open("r", encoding="utf-8", newline="") as fh:
                stations.extend(csv.DictReader(fh))

    seen_ids: set[str] = set()
    duplicate_ids: list[str] = []
    eligible_rows: list[dict[str, str]] = []
    excluded_rows: list[dict[str, str]] = []
    category_counts: Counter[str] = Counter()
    category_samples: dict[str, list[dict[str, str]]] = {}

    for row in stations:
        opis_id = row["OPIS Truckstop ID"].strip()
        if opis_id in seen_ids:
            duplicate_ids.append(opis_id)
            continue
        seen_ids.add(opis_id)

        category, reason = classify_address(row["Address"])
        category_counts[category] += 1

        record = {
            "OPIS Truckstop ID": opis_id,
            "Truckstop Name": row["Truckstop Name"],
            "Address": row["Address"],
            "City": row["City"],
            "State": row["State"],
            "Classification": category,
            "Classification_Reason": reason,
        }
        category_samples.setdefault(category, [])
        if len(category_samples[category]) < 5:
            category_samples[category].append(record)

        if category == "standard_street_address":
            eligible_rows.append(record)
        else:
            excluded_rows.append(record)

    if duplicate_ids:
        raise ValueError(f"Duplicate OPIS Truckstop IDs detected: {duplicate_ids[:10]}")
    if len(eligible_rows) + len(excluded_rows) != 6626:
        raise ValueError(
            f"Reconciliation mismatch: eligible ({len(eligible_rows)}) + excluded ({len(excluded_rows)}) != 6626"
        )

    for out_path, rows in ((OUT_ELIGIBLE, eligible_rows), (OUT_EXCLUDED, excluded_rows)):
        with out_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=AUDIT_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)

    audit_report = {
        "phase": "B1_source_data_audit_and_address_classification",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_csv": {
            "path": "data/fuel-prices-for-be-assessment.csv",
            "sha256": source_sha256,
            "modified": False,
        },
        "reconciliation": {
            "deduplicated_us_stations_total": len(seen_ids),
            "duplicate_opis_ids_count": len(duplicate_ids),
            "eligible_for_census_count": len(eligible_rows),
            "excluded_from_census_count": len(excluded_rows),
            "eligible_plus_excluded": len(eligible_rows) + len(excluded_rows),
            "reconciles_to_6626": (len(eligible_rows) + len(excluded_rows) == 6626),
        },
        "classification_counts": {
            "standard_street_address": category_counts["standard_street_address"],
            "highway_exit_address": category_counts["highway_exit_address"],
            "incomplete_address": category_counts["incomplete_address"],
            "placeholder_address": category_counts["placeholder_address"],
            "ambiguous_address": category_counts["ambiguous_address"],
            "other": category_counts["other"],
        },
        "eligible_stations_all": eligible_rows,
        "category_samples": category_samples,
    }
    OUT_AUDIT.write_text(json.dumps(audit_report, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(audit_report["reconciliation"], indent=2))
    print(json.dumps(audit_report["classification_counts"], indent=2))
    print("Source CSV SHA-256:", source_sha256)


if __name__ == "__main__":
    main()
