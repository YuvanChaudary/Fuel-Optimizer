# 02 — Dataset Preprocessing

## Audited source structure

The supplied CSV (`data/fuel-prices-for-be-assessment.csv`) contains:

- `OPIS Truckstop ID`
- `Truckstop Name`
- `Address`
- `City`
- `State`
- `Rack ID`
- `Retail Price`

Actual source dataset audit results:

| Metric | Actual count |
|---|---:|
| Raw total rows (`raw_total_rows`) | 8,151 |
| Raw unique OPIS IDs (`raw_unique_opis_ids`) | 6,738 |
| Raw duplicate excess rows (`raw_duplicate_excess_rows`) | 1,413 |
| Canadian rows excluded (`canadian_rows_excluded`, 112 unique IDs) | 620 |
| Unexpected/unclassified state rows (`unexpected_state_rows`) | 0 |
| US rows before deduplication (`us_total_rows_before_deduplication`) | 7,531 |
| Unique US OPIS IDs (`us_unique_opis_ids`) | 6,626 |
| US duplicate excess rows (`us_duplicate_excess_rows`) | 905 |
| US duplicate ID groups (`us_duplicate_id_groups`) | 568 |
| US rows belonging to duplicate IDs (`us_rows_belonging_to_duplicate_ids`) | 1,473 |
| Identity conflict groups / rows | 0 / 0 |
| Deduplicated US stations (`deduplicated_us_station_count`) | 6,626 |
| US groups with multiple station names | 227 |
| US groups with multiple retail prices | 487 |

The nine excluded Canadian province/territory codes are `AB, BC, MB, NB, NS, ON, QC, SK, YT`. All 7,531 US rows belong to recognized US state codes (0 missing values, 0 invalid OPIS IDs, 0 invalid or non-positive retail prices). Data-quality warnings observed in the source file:

- OPIS ID `70745` (`CASEYS #3752`, Mountain Lake, MN) has a punctuation-only `Address` value (`","`).
- OPIS ID `71108` (`Stuckeyâ€™s Travel Center West`, Anahuac, TX) contains UTF-8 mojibake (`â€™`) in `Truckstop Name`.
- Many `City` values contain trailing fixed-width spaces, which are trimmed during normalization.

## Duplicate metric definitions

To avoid ambiguity, the pipeline reports raw and US duplicate counts separately:

- `raw_duplicate_excess_rows`: `raw_valid_id_rows - raw_unique_opis_ids` (additional rows beyond the first per valid OPIS ID across the whole source CSV).
- `us_duplicate_excess_rows`: `us_valid_id_rows_before_deduplication - us_unique_opis_ids` (extra US rows beyond the first per US OPIS ID).
- `us_duplicate_id_groups`: number of distinct US OPIS IDs appearing more than once.
- `us_rows_belonging_to_duplicate_ids`: total number of US rows belonging to any OPIS ID group with size `> 1`.

## Preprocessing and deterministic deduplication rules

1. Read the original CSV without modifying it.
2. Validate required columns, normalize header names, and trim whitespace in string fields.
3. Normalize `State` codes to uppercase and partition into recognized US states (50 states + DC), excluded Canadian provinces (`AB, BC, MB, NB, NS, ON, QC, SK, YT`), and unexpected/unclassified codes (written to `data/unexpected_state_records.csv` when present rather than silently dropped).
4. Group recognized US records exclusively by `OPIS Truckstop ID`.
5. **Identity conflict behavior:** verify `Address`, `City`, `State`, and `Rack ID` are identical within every OPIS ID group. If any field conflicts, exclude the entire OPIS ID group from accepted stations and write it to `data/conflicting_stations.csv` with `OPIS Truckstop ID`, `Conflicting_Fields`, `Row_Count`, and distinct field values.
6. **Deterministic station-name selection:** choose `max(names, key=lambda name: (len(name), name))` among non-empty trimmed names (longest name, breaking equal-length ties lexicographically largest).
7. **Minimum positive retail price selection:** parse numeric `Retail Price`, ignore missing/non-numeric/non-positive values when selecting the minimum, and select the minimum valid positive price. Do not average prices or invent timestamps (no price timestamp exists; selected prices are an optimistic snapshot). If an OPIS ID group has no valid positive price, exclude it from accepted stations and emit it to `data/unresolved_stations.csv` with `Unresolved_Reason = missing_or_invalid_price`.
8. Join optional verified coordinate enrichment by `OPIS Truckstop ID`, validate coordinates, and write outputs + quality report.

## Coordinate enrichment and validation

The original CSV has no latitude or longitude columns. No verified coordinate enrichment file has been supplied yet, so zero stations currently have verified coordinates ready for geospatial routing.

### Optional enrichment contract

- Exact enrichment path: `data/station_coordinates_verified.csv` (passed via `--enrichment data/station_coordinates_verified.csv`).
- Required enrichment columns: `OPIS Truckstop ID`, `Latitude`, `Longitude`, `Geocode_Source`, `Geocode_Precision`, `Geocode_Confidence`, `Geocode_Notes`.
- Join strictly by `OPIS Truckstop ID`. Duplicate IDs in the enrichment CSV are quarantined (`duplicate_enrichment_id`) rather than arbitrarily resolved.
- **No-enrichment fallback (`--enrichment` omitted):** make zero external geocoding calls, fabricate zero coordinates, write `data/fuel_stations_clean.csv` with headers and 0 data rows, and write all 6,626 deduplicated US stations to `data/unresolved_stations.csv` with `Unresolved_Reason = missing_enrichment`.
- **Partial-enrichment fallback:** stations without a matching enrichment row are written to `data/unresolved_stations.csv` with `Unresolved_Reason = missing_coordinates`.

Allowed coordinate provenance should be explicit, for example:

- verified station/POI match;
- verified highway exit or junction match;
- curated coordinate with a recorded source.

Do not use a city centroid as if it were the station's location. A city centroid may be used for diagnostics or to help resolve a record, but not as an active fuel-stop coordinate. Likewise, if the API supports optional city-name inputs for trip start/finish endpoints via a separate bundled local US cities dataset, those city reference points apply strictly to trip endpoints and must never be substituted for fuel-station coordinates.

Highway exit descriptions must be matched using route number, exit number, city, and state where available. Exit number alone is ambiguous.

### Coordinate validation and CONUS bounds

Enrichment coordinates are validated through:

1. Numeric finite `Latitude` in `[-90, 90]` (failures receive `invalid_latitude`).
2. Numeric finite `Longitude` in `[-180, 180]` (failures receive `invalid_longitude`).
3. Approximate contiguous US (CONUS) rectangular bounding-box check (`24.396308 <= lat <= 49.384358`, `-124.848974 <= lon <= -66.885444`); coordinates outside these bounds receive `unsupported_region`.

**Known limitation:** Milestone 1 performs a rectangular CONUS bounding-box check only — it is not an exact US land-boundary test and does **not** perform state-polygon validation to verify that a coordinate lies inside the station's supplied `State`.

## Output file schemas

- `data/fuel_stations_clean.csv`: deduplicated US stations with consistent identity, valid positive price, and validated CONUS coordinates. Columns: `OPIS Truckstop ID`, `Truckstop Name`, `Address`, `City`, `State`, `Rack ID`, `Retail Price`, `Latitude`, `Longitude`, `Geocode_Source`, `Geocode_Precision`, `Geocode_Confidence`, `Geocode_Notes`. (0 data rows when `--enrichment` is omitted.)
- `data/unresolved_stations.csv`: deduplicated US stations excluded from geospatial matching. Contains the same 13 columns plus `Unresolved_Reason` (`missing_enrichment`, `missing_coordinates`, `invalid_latitude`, `invalid_longitude`, `unsupported_region`, `missing_or_invalid_price`, or `duplicate_enrichment_id`).
- `data/conflicting_stations.csv` (generated when identity conflicts exist): `OPIS Truckstop ID`, `Conflicting_Fields`, `Row_Count`, `Addresses`, `Cities`, `States`, `Rack_IDs`.
- `data/unexpected_state_records.csv` (generated when unexpected state codes exist): raw normalized source columns for unclassified records.
- `data/data_quality_report.json`: machine-readable JSON audit covering `source_audit`, `geographic_classification`, `us_deduplication`, `coordinate_enrichment`, `output_reconciliation`, and `processing_info`.

## Count reconciliation rules

`scripts/preprocess_stations.py` enforces strict reconciliation before exiting with status `0`:

- `canadian_rows_excluded + us_total_rows_before_deduplication + unexpected_state_rows == raw_total_rows`
- `us_unique_opis_ids - identity_conflict_groups == deduplicated_us_station_count`
- `accepted_coordinate_station_count + unresolved_station_count == deduplicated_us_station_count`
- `clean_output_rows == accepted_coordinate_station_count`
- `unresolved_output_rows == unresolved_station_count`
- `conflicting_output_rows == identity_conflict_groups`

Both `deduplicated_us_station_count` (pre-price-eligibility) and `price_eligible_us_station_count` (post-price-eligibility) are recorded in `data/data_quality_report.json`, and stations lacking a valid positive price are explicitly placed in `data/unresolved_stations.csv` (`missing_or_invalid_price`) so no record disappears from the audit.

## Running preprocessing and tests

Run preprocessing without enrichment:

```bash
python scripts/preprocess_stations.py --input data/fuel-prices-for-be-assessment.csv
```

Run preprocessing with verified coordinate enrichment:

```bash
python scripts/preprocess_stations.py --input data/fuel-prices-for-be-assessment.csv --enrichment data/station_coordinates_verified.csv
```

Run the preprocessing unit test suite (`tests/test_preprocessing.py`):

```bash
python -m unittest tests/test_preprocessing.py -v
```

(`pytest tests/test_preprocessing.py -v` is also supported when `pytest` is installed.)

## Determinism

The same source CSV and same enrichment inputs produce byte-for-byte identical `fuel_stations_clean.csv` and `unresolved_stations.csv` outputs across repeated executions (the UTC `processing_timestamp` is isolated inside `processing_info` in `data_quality_report.json`). Rows are sorted numerically by `OPIS Truckstop ID` before writing.
