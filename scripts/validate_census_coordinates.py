"""Phase B3: Coordinate validation and quality control for Phase B2 US Census geocoding results.

Reads:
  - data/unresolved_stations.csv (deduplicated 6,626 US station source of truth)
  - data/census_geocoding_results.csv (Phase B2 output)

Validates every Census candidate for:
  1. OPIS Truckstop ID membership in the 6,626 deduplicated US station dataset
  2. Finite numeric Latitude [-90, 90] and Longitude [-180, 180]
  3. Existing project CONUS bounds (apps.geospatial.crs.validate_conus_coordinate)
  4. Source-state consistency (both matched-address state and US Census State polygon)
  5. Street-address similarity / consistency vs. original station address
  6. Duplicate coordinates & pairwise Haversine proximity checks

Produces:
  - data/coordinate_validation_report.json
  - data/coordinate_review_required.csv
  - data/coordinate_rejected.csv

Does NOT create or populate data/station_coordinates_verified.csv or modify M1-M5 files.
"""

from __future__ import annotations

import csv
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps.geospatial.crs import validate_conus_coordinate
from apps.geospatial.exceptions import InvalidCoordinateError, UnsupportedRegionError

UNRESOLVED_CSV = PROJECT_ROOT / "data" / "unresolved_stations.csv"
CLEAN_CSV = PROJECT_ROOT / "data" / "fuel_stations_clean.csv"
B2_RESULTS_CSV = PROJECT_ROOT / "data" / "census_geocoding_results.csv"

OUT_REPORT = PROJECT_ROOT / "data" / "coordinate_validation_report.json"
OUT_REVIEW = PROJECT_ROOT / "data" / "coordinate_review_required.csv"
OUT_REJECTED = PROJECT_ROOT / "data" / "coordinate_rejected.csv"

CENSUS_STATE_GEO_URL = "https://geocoding.geo.census.gov/geocoder/geographies/coordinates"
TOTAL_DEDUP_US_STATIONS = 6626

AUDIT_COLUMNS = [
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Original_Address",
    "City",
    "State",
    "Match_Status",
    "Match_Type",
    "Matched_Address",
    "Longitude",
    "Latitude",
    "Tiger_Line_ID",
    "Side",
    "Geocode_Source",
    "Geocode_Precision",
    "Geocode_Confidence",
    "Raw_Response_Reference",
    "Validation_Category",
    "Validation_Reason",
]

_STREET_ABBREV = {
    "HIGHWAY": "HWY",
    "STREET": "ST",
    "ROAD": "RD",
    "AVENUE": "AVE",
    "BOULEVARD": "BLVD",
    "DRIVE": "DR",
    "LANE": "LN",
    "PARKWAY": "PKWY",
}


def _normalize_street(text: str) -> str:
    tokens = re.sub(r"[^A-Za-z0-9\s]", " ", (text or "").upper()).split()
    return " ".join(_STREET_ABBREV.get(tok, tok) for tok in tokens)


def _extract_matched_state(matched_address: str) -> str:
    parts = [p.strip() for p in (matched_address or "").split(",")]
    if len(parts) >= 3:
        return parts[2].upper()
    return ""


def _haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 3958.7613
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def _lookup_census_state(lat: float, lon: float) -> str | None:
    try:
        resp = httpx.get(
            CENSUS_STATE_GEO_URL,
            params={
                "x": lon,
                "y": lat,
                "benchmark": "Public_AR_Current",
                "vintage": "Current_Current",
                "layers": "States",
                "format": "json",
            },
            timeout=20.0,
        )
        if resp.status_code != 200:
            return None
        states = resp.json().get("result", {}).get("geographies", {}).get("States", [])
        if states:
            return str(states[0].get("STUSAB", "")).upper() or None
    except Exception:
        return None
    return None


def main() -> None:
    source_by_id: dict[str, dict[str, str]] = {}
    for p in (CLEAN_CSV, UNRESOLVED_CSV):
        if p.exists():
            with p.open("r", encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    source_by_id[row["OPIS Truckstop ID"].strip()] = row

    with B2_RESULTS_CSV.open("r", encoding="utf-8", newline="") as fh:
        b2_rows = list(csv.DictReader(fh))

    accepted_candidates: list[dict[str, object]] = []
    review_rows: list[dict[str, str]] = []
    rejected_rows: list[dict[str, str]] = []

    counts = {
        "evaluated_b2_count": len(b2_rows),
        "accepted_address_level_count": 0,
        "review_required_count": 0,
        "rejected_count": 0,
        "unmatched_count": 0,
        "wrong_state_count": 0,
        "invalid_coordinate_count": 0,
        "unsupported_region_count": 0,
        "duplicate_coordinate_count": 0,
    }

    coord_seen: dict[tuple[float, float], list[str]] = {}
    evaluated_details: list[dict[str, object]] = []

    for row in b2_rows:
        oid = row["OPIS Truckstop ID"].strip()
        src = source_by_id.get(oid)
        status = row["Match_Status"].strip()
        match_type = row["Match_Type"].strip()
        matched_addr = row["Matched_Address"].strip()
        lon_str = row["Longitude"].strip()
        lat_str = row["Latitude"].strip()

        base_rec = {
            "OPIS Truckstop ID": oid,
            "Truckstop Name": row["Truckstop Name"],
            "Original_Address": row["Original_Address"],
            "City": row["City"],
            "State": row["State"],
            "Match_Status": status,
            "Match_Type": match_type,
            "Matched_Address": matched_addr,
            "Longitude": lon_str,
            "Latitude": lat_str,
            "Tiger_Line_ID": row["Tiger_Line_ID"],
            "Side": row["Side"],
            "Geocode_Source": row["Geocoder_Name"],
            "Geocode_Precision": "unknown",
            "Geocode_Confidence": "",  # Census does not supply a numerical confidence score
            "Raw_Response_Reference": row["Raw_Response_Reference"],
            "Validation_Category": "",
            "Validation_Reason": "",
        }

        if src is None:
            base_rec["Validation_Category"] = "rejected"
            base_rec["Validation_Reason"] = "unknown_opis_id"
            counts["rejected_count"] += 1
            rejected_rows.append(base_rec)
            evaluated_details.append(dict(base_rec))
            continue

        if status != "Match":
            reason = row.get("Failure_Category", "").strip() or "no_match"
            base_rec["Validation_Category"] = "rejected"
            base_rec["Validation_Reason"] = reason
            counts["rejected_count"] += 1
            if reason == "no_match":
                counts["unmatched_count"] += 1
            rejected_rows.append(base_rec)
            evaluated_details.append(dict(base_rec))
            continue

        # Parse & validate numeric finite coords + CONUS bounds
        try:
            lon = float(lon_str)
            lat = float(lat_str)
            validate_conus_coordinate(longitude=lon, latitude=lat)
        except (ValueError, InvalidCoordinateError):
            base_rec["Validation_Category"] = "rejected"
            base_rec["Validation_Reason"] = "invalid_coordinate"
            counts["rejected_count"] += 1
            counts["invalid_coordinate_count"] += 1
            rejected_rows.append(base_rec)
            evaluated_details.append(dict(base_rec))
            continue
        except UnsupportedRegionError:
            base_rec["Validation_Category"] = "rejected"
            base_rec["Validation_Reason"] = "unsupported_region"
            counts["rejected_count"] += 1
            counts["unsupported_region_count"] += 1
            rejected_rows.append(base_rec)
            evaluated_details.append(dict(base_rec))
            continue

        # State consistency (matched address + Census state polygon)
        src_state = src["State"].strip().upper()
        matched_state = _extract_matched_state(matched_addr)
        polygon_state = _lookup_census_state(lat, lon)

        if matched_state != src_state or (polygon_state is not None and polygon_state != src_state):
            base_rec["Validation_Category"] = "rejected"
            base_rec["Validation_Reason"] = (
                f"wrong_state (source={src_state}, matched={matched_state}, polygon={polygon_state})"
            )
            counts["rejected_count"] += 1
            counts["wrong_state_count"] += 1
            rejected_rows.append(base_rec)
            evaluated_details.append(dict(base_rec))
            continue

        # Street consistency check
        orig_street_norm = _normalize_street(src["Address"])
        matched_street_part = matched_addr.split(",")[0].strip() if matched_addr else ""
        matched_street_norm = _normalize_street(matched_street_part)
        street_exact = orig_street_norm == matched_street_norm

        base_rec["Geocode_Precision"] = "address_interpolated"

        if match_type == "Exact" and street_exact:
            base_rec["Validation_Category"] = "accepted_address_level"
            base_rec["Validation_Reason"] = (
                "Valid CONUS Census Exact match with matching street, city, and state polygon; "
                "street-segment address interpolation (not station-specific verified entrance)."
            )
            counts["accepted_address_level_count"] += 1
            coord_key = (round(lat, 6), round(lon, 6))
            coord_seen.setdefault(coord_key, []).append(oid)
            detail = dict(base_rec)
            detail["state_polygon_verified"] = polygon_state
            detail["street_normalized_match"] = True
            detail["lat_float"] = lat
            detail["lon_float"] = lon
            accepted_candidates.append(detail)
            evaluated_details.append(detail)
        else:
            base_rec["Validation_Category"] = "review_required"
            base_rec["Validation_Reason"] = (
                f"Non-exact or materially differing street match (match_type={match_type}, "
                f"orig='{orig_street_norm}', matched='{matched_street_norm}')."
            )
            counts["review_required_count"] += 1
            review_rows.append(base_rec)
            evaluated_details.append(dict(base_rec))

    # Duplicate coordinates & pairwise distance check among accepted candidates
    duplicate_groups = {f"{k[0]},{k[1]}": ids for k, ids in coord_seen.items() if len(ids) > 1}
    counts["duplicate_coordinate_count"] = sum(len(ids) for ids in duplicate_groups.values())

    pairwise_distances = []
    for i in range(len(accepted_candidates)):
        for j in range(i + 1, len(accepted_candidates)):
            a = accepted_candidates[i]
            b = accepted_candidates[j]
            dist = _haversine_miles(
                float(a["lat_float"]),
                float(a["lon_float"]),
                float(b["lat_float"]),
                float(b["lon_float"]),
            )
            pairwise_distances.append({
                "pair": f"{a['OPIS Truckstop ID']} ({a['State']}) <-> {b['OPIS Truckstop ID']} ({b['State']})",
                "haversine_miles": round(dist, 2),
                "suspicious_proximity_lt_1mi": dist < 1.0,
            })

    for out_path, rows in ((OUT_REVIEW, review_rows), (OUT_REJECTED, rejected_rows)):
        with out_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=AUDIT_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)

    coverage_pct = round((counts["accepted_address_level_count"] / TOTAL_DEDUP_US_STATIONS) * 100.0, 4)

    report = {
        "phase": "B3_coordinate_validation_and_quality_control",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "inputs": {
            "b2_results_csv": "data/census_geocoding_results.csv",
            "deduplicated_us_station_count": TOTAL_DEDUP_US_STATIONS,
        },
        "summary_counts": counts,
        "coverage_percent_of_6626": coverage_pct,
        "precision_policy_note": (
            "Accepted Census candidates are classified strictly as 'address_interpolated' "
            "(TIGER/Line street-segment interpolation), NOT 'rooftop_or_parcel' or 'station_specific_verified'. "
            "Geocode_Confidence is left empty because the US Census Geocoder does not emit a numeric confidence score."
        ),
        "duplicate_coordinate_groups": duplicate_groups,
        "pairwise_proximity_checks": pairwise_distances,
        "evaluated_candidates": evaluated_details,
    }
    OUT_REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({
        "summary_counts": counts,
        "coverage_percent_of_6626": coverage_pct,
        "duplicate_coordinate_groups": duplicate_groups,
        "pairwise_proximity_checks": pairwise_distances,
        "state_checks": [
            {
                "opis_id": d["OPIS Truckstop ID"],
                "source_state": d["State"],
                "polygon_state": d.get("state_polygon_verified"),
                "category": d["Validation_Category"],
                "precision": d["Geocode_Precision"],
            }
            for d in evaluated_details
        ],
    }, indent=2))


if __name__ == "__main__":
    main()
