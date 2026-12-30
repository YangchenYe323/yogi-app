"""Read and normalise capture metadata from the archival RAF with ExifTool."""

from __future__ import annotations

import json
import math
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class RafMetadata:
    taken_on: date | None
    camera: str | None
    lens: str | None
    focal_length_mm: float | None
    focal_length_35mm: int | None
    aperture: float | None
    exposure_time_seconds: float | None
    iso: int | None
    gps_lat: float | None
    gps_lon: float | None

    @property
    def gps(self) -> tuple[float, float] | None:
        if self.gps_lat is None or self.gps_lon is None:
            return None
        return self.gps_lat, self.gps_lon


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _to_int(value: Any) -> int | None:
    number = _to_float(value)
    return int(round(number)) if number is not None else None


def _display_make(make: str) -> str:
    if make.upper() == "FUJIFILM":
        return "Fujifilm"
    if make.isupper():
        return make.title()
    return make


def display_camera(make: str, model: str) -> str | None:
    make = _display_make(make.strip())
    model = model.strip()
    if not make and not model:
        return None
    if not make:
        return model
    if not model:
        return make
    if model.lower().startswith(make.lower()):
        return model
    return f"{make} {model}"


def parse_capture_date(value: Any) -> date | None:
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return datetime.strptime(value[:10], "%Y:%m:%d").date()
    except ValueError:
        return None


def parse_gps(data: Mapping[str, Any]) -> tuple[float | None, float | None]:
    latitude = _to_float(data.get("GPSLatitude"))
    longitude = _to_float(data.get("GPSLongitude"))
    if latitude is None or longitude is None:
        return None, None

    # ExifTool -n normally emits signed decimal degrees. Apply the hemisphere
    # refs defensively for writers that emit unsigned values.
    lat_ref = str(data.get("GPSLatitudeRef", "")).strip().upper()
    lon_ref = str(data.get("GPSLongitudeRef", "")).strip().upper()
    if lat_ref in {"S", "SOUTH"} and latitude > 0:
        latitude = -latitude
    if lon_ref in {"W", "WEST"} and longitude > 0:
        longitude = -longitude
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None, None
    return latitude, longitude


def read_raf_metadata(path: Path) -> RafMetadata:
    command = [
        "exiftool",
        "-j",
        "-n",
        "-Make",
        "-Model",
        "-LensModel",
        "-LensID",
        "-FocalLength",
        "-FocalLengthIn35mmFormat",
        "-FNumber",
        "-ExposureTime",
        "-ISO",
        "-DateTimeOriginal",
        "-GPSLatitude",
        "-GPSLongitude",
        "-GPSLatitudeRef",
        "-GPSLongitudeRef",
        str(path),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"ExifTool failed on RAF: {result.stderr.strip()[:500]}")
    rows = json.loads(result.stdout)
    if not rows:
        raise RuntimeError("ExifTool returned no metadata for the RAF")
    data: dict[str, Any] = rows[0]

    make = str(data.get("Make") or "")
    model = str(data.get("Model") or "")
    focal = _to_float(data.get("FocalLength"))
    aperture = _to_float(data.get("FNumber"))
    latitude, longitude = parse_gps(data)

    return RafMetadata(
        taken_on=parse_capture_date(data.get("DateTimeOriginal")),
        camera=display_camera(make, model),
        lens=str(data.get("LensModel") or data.get("LensID") or "").strip() or None,
        focal_length_mm=round(focal, 1) if focal is not None else None,
        focal_length_35mm=_to_int(data.get("FocalLengthIn35mmFormat")),
        aperture=round(aperture, 1) if aperture is not None else None,
        exposure_time_seconds=_to_float(data.get("ExposureTime")),
        iso=_to_int(data.get("ISO")),
        gps_lat=latitude,
        gps_lon=longitude,
    )
