"""Lazy, thread-safe Shapely STRtree spatial index for verified fuel stations."""

from __future__ import annotations

import csv
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from shapely import Point
from shapely.geometry.base import BaseGeometry
from shapely.strtree import STRtree

from apps.geospatial.config import CONUS_PROJECTED_CRS, DEFAULT_CLEAN_STATIONS_PATH
from apps.geospatial.crs import project_to_conus, validate_finite_number
from apps.geospatial.exceptions import StationDatasetError

REQUIRED_CLEAN_STATION_COLUMNS: tuple[str, ...] = (
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Rack ID",
    "Retail Price",
    "Latitude",
    "Longitude",
    "Geocode_Source",
    "Geocode_Precision",
    "Geocode_Confidence",
    "Geocode_Notes",
)


@dataclass(frozen=True)
class StationRecord:
    """Immutable fuel-station record preserving original WGS84 coordinates and provenance."""

    station_id: str
    name: str
    address: str
    city: str
    state: str
    rack_id: str
    retail_price: float
    latitude: float
    longitude: float
    geocode_source: str = ""
    geocode_precision: str = ""
    geocode_confidence: str = ""
    geocode_notes: str = ""


@dataclass(frozen=True)
class IndexedStation:
    """Fuel station paired with its projected EPSG:5070 Point geometry."""

    station: StationRecord
    projected_point: Point
    x_meters: float
    y_meters: float


@dataclass(frozen=True)
class DatasetFingerprint:
    """Cache identity capturing dataset path, file metadata, version token, and CRS."""

    dataset_path: str
    mtime_ns: int | None
    size_bytes: int | None
    dataset_version: str
    projected_crs: str


class StationSpatialIndex:
    """Reusable Shapely STRtree index over projected EPSG:5070 station geometries."""

    def __init__(
        self,
        indexed_stations: Sequence[IndexedStation],
        fingerprint: DatasetFingerprint | None = None,
        build_duration_ms: float = 0.0,
    ) -> None:
        self._stations: tuple[IndexedStation, ...] = tuple(indexed_stations)
        self._fingerprint = fingerprint
        self._build_duration_ms = build_duration_ms
        self._tree: STRtree | None = (
            STRtree([item.projected_point for item in self._stations])
            if self._stations
            else None
        )

    @property
    def count(self) -> int:
        """Return the number of indexed stations."""
        return len(self._stations)

    @property
    def is_empty(self) -> bool:
        """Return True when zero stations are indexed."""
        return len(self._stations) == 0

    @property
    def fingerprint(self) -> DatasetFingerprint | None:
        """Return the dataset fingerprint associated with this index."""
        return self._fingerprint

    @property
    def build_duration_ms(self) -> float:
        """Return measured index construction time in milliseconds."""
        return self._build_duration_ms

    @property
    def stations(self) -> tuple[IndexedStation, ...]:
        """Return immutable tuple of all indexed stations."""
        return self._stations

    def query(
        self,
        geometry: BaseGeometry,
        predicate: str | None = None,
    ) -> list[IndexedStation]:
        """Query the STRtree with a projected EPSG:5070 geometry.

        When predicate is None, Shapely's STRtree returns bounding-box candidates;
        callers performing corridor filtering must still verify exact geometry.
        """
        if self._tree is None:
            return []

        raw_matches = (
            self._tree.query(geometry, predicate=predicate)
            if predicate is not None
            else self._tree.query(geometry)
        )
        # Shapely 2.x returns integer indices into self._stations.
        indices = sorted(int(idx) for idx in raw_matches)
        return [self._stations[idx] for idx in indices]


def load_clean_stations_csv(csv_path: Path) -> list[StationRecord]:
    """Load validated fuel stations from Milestone 1 clean CSV output.

    Supports header-only empty datasets cleanly by returning an empty list.
    """
    if not csv_path.is_file():
        raise StationDatasetError(f"Clean stations CSV not found: {csv_path}")

    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise StationDatasetError(f"Clean stations CSV has no header row: {csv_path}")

        headers = [col.strip() for col in reader.fieldnames]
        missing = [col for col in REQUIRED_CLEAN_STATION_COLUMNS if col not in headers]
        if missing:
            raise StationDatasetError(
                f"Clean stations CSV missing required columns: {', '.join(missing)}"
            )

        stations: list[StationRecord] = []
        for row_num, raw_row in enumerate(reader, start=2):
            try:
                price = validate_finite_number(float((raw_row["Retail Price"] or "").strip()), "Retail Price")
                lat = float((raw_row["Latitude"] or "").strip())
                lon = float((raw_row["Longitude"] or "").strip())
            except (TypeError, ValueError) as exc:
                raise StationDatasetError(
                    f"Invalid numeric field in {csv_path} at line {row_num}: {exc}"
                ) from exc

            station_id = (raw_row["OPIS Truckstop ID"] or "").strip()
            if not station_id:
                raise StationDatasetError(
                    f"Blank OPIS Truckstop ID in {csv_path} at line {row_num}."
                )

            stations.append(
                StationRecord(
                    station_id=station_id,
                    name=(raw_row["Truckstop Name"] or "").strip(),
                    address=(raw_row["Address"] or "").strip(),
                    city=(raw_row["City"] or "").strip(),
                    state=(raw_row["State"] or "").strip().upper(),
                    rack_id=(raw_row["Rack ID"] or "").strip(),
                    retail_price=price,
                    latitude=lat,
                    longitude=lon,
                    geocode_source=(raw_row["Geocode_Source"] or "").strip(),
                    geocode_precision=(raw_row["Geocode_Precision"] or "").strip(),
                    geocode_confidence=(raw_row["Geocode_Confidence"] or "").strip(),
                    geocode_notes=(raw_row["Geocode_Notes"] or "").strip(),
                )
            )
    return stations


def build_station_spatial_index(
    stations: Sequence[StationRecord],
    fingerprint: DatasetFingerprint | None = None,
) -> StationSpatialIndex:
    """Project validated WGS84 station coordinates to EPSG:5070 and build an STRtree."""
    start_ns = time.perf_counter_ns()
    indexed: list[IndexedStation] = []
    seen_ids: set[str] = set()

    for station in stations:
        if station.station_id in seen_ids:
            raise StationDatasetError(
                f"Duplicate station_id '{station.station_id}' encountered when building spatial index."
            )
        seen_ids.add(station.station_id)

        projected = project_to_conus(longitude=station.longitude, latitude=station.latitude)
        indexed.append(
            IndexedStation(
                station=station,
                projected_point=Point(projected.x_meters, projected.y_meters),
                x_meters=projected.x_meters,
                y_meters=projected.y_meters,
            )
        )

    elapsed_ms = (time.perf_counter_ns() - start_ns) / 1_000_000.0
    return StationSpatialIndex(
        indexed_stations=indexed,
        fingerprint=fingerprint,
        build_duration_ms=elapsed_ms,
    )


def compute_dataset_fingerprint(
    csv_path: Path,
    dataset_version: str = "",
    projected_crs: str = CONUS_PROJECTED_CRS,
) -> DatasetFingerprint:
    """Build a fingerprint from dataset path, file stat metadata, version token, and CRS."""
    resolved = csv_path.resolve()
    if not resolved.is_file():
        raise StationDatasetError(f"Clean stations CSV not found: {resolved}")
    stat = resolved.stat()
    return DatasetFingerprint(
        dataset_path=str(resolved),
        mtime_ns=stat.st_mtime_ns,
        size_bytes=stat.st_size,
        dataset_version=dataset_version,
        projected_crs=projected_crs,
    )


class SpatialIndexManager:
    """Thread-safe lazy cache manager for once-per-process StationSpatialIndex."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cached_index: StationSpatialIndex | None = None
        self._build_count = 0

    @property
    def build_count(self) -> int:
        """Return total number of index builds performed by this manager."""
        with self._lock:
            return self._build_count

    @property
    def is_initialized(self) -> bool:
        """Return True if an index instance is currently cached."""
        with self._lock:
            return self._cached_index is not None

    def get_index(
        self,
        csv_path: Path = DEFAULT_CLEAN_STATIONS_PATH,
        dataset_version: str = "",
        force_rebuild: bool = False,
    ) -> StationSpatialIndex:
        """Return cached index if fingerprint matches, otherwise lazily build under lock."""
        fingerprint = compute_dataset_fingerprint(
            csv_path=csv_path,
            dataset_version=dataset_version,
            projected_crs=CONUS_PROJECTED_CRS,
        )

        with self._lock:
            if (
                not force_rebuild
                and self._cached_index is not None
                and self._cached_index.fingerprint == fingerprint
            ):
                return self._cached_index

            stations = load_clean_stations_csv(csv_path)
            index = build_station_spatial_index(stations, fingerprint=fingerprint)
            self._cached_index = index
            self._build_count += 1
            return index

    def invalidate(self) -> None:
        """Clear the cached spatial index so the next query rebuilds it lazily."""
        with self._lock:
            self._cached_index = None


_DEFAULT_INDEX_MANAGER = SpatialIndexManager()


def get_station_spatial_index(
    csv_path: Path = DEFAULT_CLEAN_STATIONS_PATH,
    dataset_version: str = "",
    force_rebuild: bool = False,
) -> StationSpatialIndex:
    """Obtain the process-level lazily initialized StationSpatialIndex."""
    return _DEFAULT_INDEX_MANAGER.get_index(
        csv_path=csv_path,
        dataset_version=dataset_version,
        force_rebuild=force_rebuild,
    )


def invalidate_station_spatial_index() -> None:
    """Invalidate the process-level cached StationSpatialIndex."""
    _DEFAULT_INDEX_MANAGER.invalidate()
