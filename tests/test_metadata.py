from datetime import date

from yogi_worker.metadata import RafMetadata, display_camera, parse_capture_date, parse_gps


def test_fujifilm_camera_name() -> None:
    assert display_camera("FUJIFILM", "X-S20") == "Fujifilm X-S20"


def test_camera_name_does_not_repeat_prefix() -> None:
    assert display_camera("Fujifilm", "Fujifilm X-S20") == "Fujifilm X-S20"


def test_capture_date() -> None:
    assert parse_capture_date("2026:05:13 09:53:25") == date(2026, 5, 13)
    assert parse_capture_date("not a date") is None


def test_gps_with_hemisphere_refs() -> None:
    latitude, longitude = parse_gps(
        {
            "GPSLatitude": 35.5282308333333,
            "GPSLongitude": 138.760120277778,
            "GPSLatitudeRef": "South",
            "GPSLongitudeRef": "West",
        }
    )
    assert latitude == -35.5282308333333
    assert longitude == -138.760120277778


def test_invalid_gps_is_dropped() -> None:
    assert parse_gps({"GPSLatitude": 120, "GPSLongitude": 10}) == (None, None)
    assert parse_gps({}) == (None, None)


def test_metadata_gps_property() -> None:
    metadata = RafMetadata(
        taken_on=None,
        camera=None,
        lens=None,
        focal_length_mm=None,
        focal_length_35mm=None,
        aperture=None,
        exposure_time_seconds=None,
        iso=None,
        gps_lat=35.5,
        gps_lon=138.7,
    )
    assert metadata.gps == (35.5, 138.7)
