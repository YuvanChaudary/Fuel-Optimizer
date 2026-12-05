"""Phase B2: Official US Census Batch Geocoder runner for eligible standard street addresses.

Reads `data/geocoding_input_census.csv` (Phase B1 eligible records only), submits them to the
official US Census Bureau Batch Geocoder (`locations/addressbatch`), preserves exact batch
input and raw responses in `data/census_geocoding_raw/` without overwriting prior files, and
writes:
  - data/census_geocoding_results.csv
  - data/geocoding_batch_report.json
"""

from __future__ import annotations

import csv
import io
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_CSV = PROJECT_ROOT / "data" / "geocoding_input_census.csv"
RAW_DIR = PROJECT_ROOT / "data" / "census_geocoding_raw"
RESULTS_CSV = PROJECT_ROOT / "data" / "census_geocoding_results.csv"
REPORT_JSON = PROJECT_ROOT / "data" / "geocoding_batch_report.json"

CENSUS_ENDPOINT = "https://geocoding.geo.census.gov/geocoder/locations/addressbatch"
CENSUS_BENCHMARK = "Public_AR_Current"
GEOCODER_NAME = "US_Census_Bureau_Batch_Geocoder"
MAX_BATCH_SIZE = 10000

RESULT_COLUMNS = [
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
    "Geocoder_Name",
    "Processing_Timestamp",
    "Raw_Response_Reference",
    "Failure_Category",
]


def _parse_lon_lat(coord_str: str) -> tuple[str, str, bool]:
    """Parse Census 'longitude,latitude' string into finite (lon_str, lat_str, is_valid)."""
    raw = (coord_str or "").strip()
    if "," not in raw:
        return ("", "", False)
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 2:
        return ("", "", False)
    try:
        lon = float(parts[0])
        lat = float(parts[1])
    except ValueError:
        return ("", "", False)
    if not (math.isfinite(lon) and math.isfinite(lat)):
        return ("", "", False)
    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        return ("", "", False)
    return (parts[0], parts[1], True)


def main() -> None:
    if not INPUT_CSV.exists():
        raise FileNotFoundError(f"Missing Phase B1 eligible input file: {INPUT_CSV}")

    with INPUT_CSV.open("r", encoding="utf-8", newline="") as fh:
        eligible_rows = list(csv.DictReader(fh))

    if not eligible_rows:
        raise ValueError("No eligible rows found in geocoding_input_census.csv")

    by_id: dict[str, dict[str, str]] = {}
    for row in eligible_rows:
        opis_id = row["OPIS Truckstop ID"].strip()
        if opis_id in by_id:
            raise ValueError(f"Duplicate OPIS Truckstop ID in B1 input: {opis_id}")
        by_id[opis_id] = row

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc)
    ts_slug = run_ts.strftime("%Y%m%dT%H%M%SZ")
    ts_iso = run_ts.isoformat()

    parsed_by_id: dict[str, dict[str, str]] = {}
    batch_request_count = 0
    errors: list[str] = []

    for batch_idx in range(0, len(eligible_rows), MAX_BATCH_SIZE):
        batch_num = (batch_idx // MAX_BATCH_SIZE) + 1
        chunk = eligible_rows[batch_idx : batch_idx + MAX_BATCH_SIZE]

        # Build Census 5-column headerless CSV: Unique ID, Street address, City, State, ZIP
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        for row in chunk:
            writer.writerow([
                row["OPIS Truckstop ID"].strip(),
                row["Address"].strip(),
                row["City"].strip(),
                row["State"].strip(),
                "",
            ])
        batch_input_bytes = buf.getvalue().encode("utf-8")

        raw_input_path = RAW_DIR / f"batch_{batch_num:03d}_input_{ts_slug}.csv"
        raw_resp_path = RAW_DIR / f"batch_{batch_num:03d}_response_{ts_slug}.csv"
        raw_input_path.write_bytes(batch_input_bytes)
        raw_ref = str(raw_resp_path.relative_to(PROJECT_ROOT)).replace("\\", "/")

        batch_request_count += 1
        try:
            with httpx.Client(timeout=httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0)) as client:
                resp = client.post(
                    CENSUS_ENDPOINT,
                    data={"benchmark": CENSUS_BENCHMARK},
                    files={"addressFile": (raw_input_path.name, batch_input_bytes, "text/csv")},
                )
        except httpx.TimeoutException as exc:
            errors.append(f"Batch {batch_num} timed out: {exc}")
            for row in chunk:
                oid = row["OPIS Truckstop ID"].strip()
                parsed_by_id[oid] = {
                    "Match_Status": "Request_Failed",
                    "Match_Type": "",
                    "Matched_Address": "",
                    "Longitude": "",
                    "Latitude": "",
                    "Tiger_Line_ID": "",
                    "Side": "",
                    "Raw_Response_Reference": raw_ref,
                    "Failure_Category": "timeout",
                }
            continue
        except httpx.RequestError as exc:
            errors.append(f"Batch {batch_num} request error: {exc}")
            for row in chunk:
                oid = row["OPIS Truckstop ID"].strip()
                parsed_by_id[oid] = {
                    "Match_Status": "Request_Failed",
                    "Match_Type": "",
                    "Matched_Address": "",
                    "Longitude": "",
                    "Latitude": "",
                    "Tiger_Line_ID": "",
                    "Side": "",
                    "Raw_Response_Reference": raw_ref,
                    "Failure_Category": "request_failed",
                }
            continue

        raw_resp_path.write_bytes(resp.content)

        if resp.status_code != 200:
            errors.append(f"Batch {batch_num} returned HTTP {resp.status_code}")
            for row in chunk:
                oid = row["OPIS Truckstop ID"].strip()
                parsed_by_id[oid] = {
                    "Match_Status": f"HTTP_{resp.status_code}",
                    "Match_Type": "",
                    "Matched_Address": "",
                    "Longitude": "",
                    "Latitude": "",
                    "Tiger_Line_ID": "",
                    "Side": "",
                    "Raw_Response_Reference": raw_ref,
                    "Failure_Category": "request_failed",
                }
            continue

        resp_text = resp.content.decode("utf-8", errors="replace")
        reader = csv.reader(io.StringIO(resp_text))
        for rec in reader:
            if not rec or not rec[0].strip():
                continue
            oid = rec[0].strip()
            if oid not in by_id:
                errors.append(f"Unexpected OPIS ID in Census response: {oid}")
                continue
            status = rec[2].strip() if len(rec) > 2 else ""
            match_type = rec[3].strip() if len(rec) > 3 else ""
            matched_addr = rec[4].strip() if len(rec) > 4 else ""
            coords_raw = rec[5].strip() if len(rec) > 5 else ""
            tiger_id = rec[6].strip() if len(rec) > 6 else ""
            side = rec[7].strip() if len(rec) > 7 else ""

            if status == "Match":
                lon, lat, valid = _parse_lon_lat(coords_raw)
                failure_cat = "" if valid else "missing_coordinates"
            elif status == "No_Match":
                lon, lat, failure_cat = "", "", "no_match"
            elif status == "Tie":
                lon, lat, failure_cat = "", "", "ambiguous_match"
            else:
                lon, lat, failure_cat = "", "", "invalid_response"

            parsed_by_id[oid] = {
                "Match_Status": status,
                "Match_Type": match_type,
                "Matched_Address": matched_addr,
                "Longitude": lon,
                "Latitude": lat,
                "Tiger_Line_ID": tiger_id,
                "Side": side,
                "Raw_Response_Reference": raw_ref,
                "Failure_Category": failure_cat,
            }

        # Ensure every submitted ID in this chunk is accounted for
        for row in chunk:
            oid = row["OPIS Truckstop ID"].strip()
            if oid not in parsed_by_id:
                errors.append(f"Missing OPIS ID in Census response: {oid}")
                parsed_by_id[oid] = {
                    "Match_Status": "Missing_From_Response",
                    "Match_Type": "",
                    "Matched_Address": "",
                    "Longitude": "",
                    "Latitude": "",
                    "Tiger_Line_ID": "",
                    "Side": "",
                    "Raw_Response_Reference": raw_ref,
                    "Failure_Category": "invalid_response",
                }

    final_rows: list[dict[str, str]] = []
    matched_count = 0
    unmatched_count = 0
    ambiguous_count = 0
    failed_count = 0
    valid_coord_count = 0

    for row in eligible_rows:
        oid = row["OPIS Truckstop ID"].strip()
        p = parsed_by_id[oid]
        fc = p["Failure_Category"]
        if p["Match_Status"] == "Match" and fc == "":
            matched_count += 1
            valid_coord_count += 1
        elif fc == "no_match":
            unmatched_count += 1
        elif fc == "ambiguous_match":
            ambiguous_count += 1
        else:
            failed_count += 1

        final_rows.append({
            "OPIS Truckstop ID": oid,
            "Truckstop Name": row["Truckstop Name"],
            "Original_Address": row["Address"],
            "City": row["City"],
            "State": row["State"],
            "Match_Status": p["Match_Status"],
            "Match_Type": p["Match_Type"],
            "Matched_Address": p["Matched_Address"],
            "Longitude": p["Longitude"],
            "Latitude": p["Latitude"],
            "Tiger_Line_ID": p["Tiger_Line_ID"],
            "Side": p["Side"],
            "Geocoder_Name": GEOCODER_NAME,
            "Processing_Timestamp": ts_iso,
            "Raw_Response_Reference": p["Raw_Response_Reference"],
            "Failure_Category": fc,
        })

    with RESULTS_CSV.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=RESULT_COLUMNS)
        writer.writeheader()
        writer.writerows(final_rows)

    reconciled = (
        len(final_rows) == len(eligible_rows)
        and {r["OPIS Truckstop ID"] for r in final_rows} == set(by_id.keys())
        and (matched_count + unmatched_count + ambiguous_count + failed_count == len(eligible_rows))
    )

    report = {
        "phase": "B2_official_us_census_batch_geocoding",
        "processing_date_utc": ts_iso,
        "source_file": "data/geocoding_input_census.csv",
        "geocoder_name": GEOCODER_NAME,
        "geocoder_endpoint": CENSUS_ENDPOINT,
        "benchmark": CENSUS_BENCHMARK,
        "submitted_count": len(eligible_rows),
        "matched_count": matched_count,
        "unmatched_count": unmatched_count,
        "ambiguous_count": ambiguous_count,
        "failed_count": failed_count,
        "valid_coordinate_pairs_count": valid_coord_count,
        "batch_request_count": batch_request_count,
        "reconciled_all_submitted_ids": reconciled,
        "errors": errors,
        "individual_results": final_rows,
    }
    REPORT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
