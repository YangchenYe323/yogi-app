"""Optional reverse geocoding through OpenStreetMap Nominatim.

The worker asks Nominatim for a town-level English place label only when a
photo has GPS and its ``location_label`` is blank. Nominatim responses are
external JSON; the TypedDicts below document the subset this module reads and
are not runtime validation. Coordinates are decimal-degree strings in WGS84.

Example reverse response, trimmed to the fields used here (``format=jsonv2``,
``zoom=14``, ``addressdetails=1``, ``accept-language=en``)::

    {
      "place_id": 123456789,
      "licence": "Data © OpenStreetMap contributors, ODbL",
      "osm_type": "node",
      "osm_id": 123456789,
      "lat": "35.5282308333333",
      "lon": "138.760120277778",
      "display_name": "Kawaguchi, Fujikawaguchiko, Minamitsuru County, Yamanashi, Japan",
      "address": {
        "quarter": "Kawaguchi",
        "town": "Fujikawaguchiko",
        "county": "Minamitsuru County",
        "province": "Yamanashi Prefecture",
        "postcode": "401-0392",
        "country": "Japan",
        "country_code": "jp"
      },
      "boundingbox": ["35.4900", "35.5600", "138.7000", "138.8100"]
    }

See https://nominatim.org/release-docs/latest/api/Reverse/ and the worker's
README for the public-service usage policy.
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any, TypedDict, cast

from yogi_worker.config import (
    GEOCODE_ADVISORY_LOCK_ID,
    NOMINATIM_MIN_INTERVAL_SECONDS,
    get_settings,
)
from yogi_worker.database import connect


class NominatimAddress(TypedDict, total=False):
    """Address components that Nominatim may return for a reverse query.

    Not every key is present in every country. The fields this worker checks,
    in priority order, are documented on :func:`compose_place_label`. All
    values are display strings as returned by the API.
    """

    city: str
    town: str
    village: str
    municipality: str
    hamlet: str
    suburb: str
    quarter: str
    county: str
    state: str
    province: str
    region: str
    state_district: str
    country: str
    country_code: str
    postcode: str


class NominatimReverseResponse(TypedDict, total=False):
    """Subset of a Nominatim reverse-geocode JSON object.

    Coordinates (``lat``/``lon``) are decimal-degree strings. A real response
    may also include fields such as ``category``, ``type``, ``place_rank``,
    ``importance``, ``addresstype``, and ``name``; this module ignores them.
    """

    place_id: int
    licence: str
    osm_type: str
    osm_id: int
    lat: str
    lon: str
    display_name: str
    address: NominatimAddress
    boundingbox: list[str]


def _address_part(address: Mapping[str, Any], keys: tuple[str, ...]) -> str | None:
    """Return the first non-empty string value for ``keys``, if any."""
    for key in keys:
        value = address.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def compose_place_label(payload: NominatimReverseResponse) -> str | None:
    """Build a short heading from a Nominatim reverse response.

    The full ``display_name`` is often too long for the photo heading, so this
    picks a locality and a region from ``address``. It falls back to
    ``display_name`` only when the address has no usable locality/region, and
    returns at most 200 characters (the database column's limit).

    Args:
        payload: A Nominatim reverse response (see :class:`NominatimReverseResponse`).
            The keys that matter are ``address`` and ``display_name``. Extra
            Nominatim fields are ignored.

    Returns:
        A label such as ``"Fujikawaguchiko, Yamanashi Prefecture"``, or
        ``None`` when neither address components nor a display name exist.

    Selection order:
        Locality: city, town, village, municipality, hamlet, suburb, quarter,
        county. Region: state, province, region, state_district, county. If
        both exist and differ, the result is ``"{locality}, {region}"``.
    """
    address = payload.get("address")
    if not isinstance(address, Mapping):
        return None

    locality = _address_part(
        address,
        ("city", "town", "village", "municipality", "hamlet", "suburb", "quarter", "county"),
    )
    region = _address_part(address, ("state", "province", "region", "state_district", "county"))

    if locality and region and locality.casefold() != region.casefold():
        label = f"{locality}, {region}"
    else:
        label = locality or region or _address_part(address, ("country",))

    if not label:
        display_name = payload.get("display_name")
        label = display_name.strip() if isinstance(display_name, str) else None
    return label[:200] if label else None


def reverse_geocode_label(latitude: float, longitude: float) -> str | None:
    """Reverse-geocode one coordinate with the public Nominatim service.

    The request is server-side and uses a custom User-Agent. It asks for
    town-level detail (``zoom=14``) and English names, and makes no retries.
    The result is not cached here; the caller stores it on the photo and future
    jobs reuse the stored label.

    The worker holds a PostgreSQL session advisory lock for the duration of the
    request and sleeps :data:`~yogi_worker.config.NOMINATIM_MIN_INTERVAL_SECONDS`
    before sending, so this application's requests are spaced at least 1.1
    seconds apart across Modal containers (the public policy limit is one per
    second).

    Args:
        latitude: WGS84 latitude in decimal degrees, in ``[-90, 90]``.
        longitude: WGS84 longitude in decimal degrees, in ``[-180, 180]``.

    Returns:
        A short English place label, or ``None`` if the response has no usable
        address/display name. Coordinates remain available in the photo row as
        a fallback heading.

    Raises:
        Exception: HTTP, timeout, JSON-decoding, or database errors are allowed
            to propagate. The metadata stage treats geocoding as optional and
            records a warning without failing the job.
    """
    settings = get_settings()
    query = urllib.parse.urlencode(
        {
            "format": "jsonv2",
            "lat": f"{latitude:.10f}",
            "lon": f"{longitude:.10f}",
            "zoom": 14,
            "addressdetails": 1,
            "accept-language": "en",
        }
    )
    request = urllib.request.Request(
        f"{settings.nominatim_url}/reverse?{query}",
        headers={
            "User-Agent": settings.nominatim_user_agent,
            "Accept": "application/json",
            "Accept-Language": "en",
        },
    )

    connection = connect()
    try:
        connection.execute("select pg_advisory_lock(%s)", (GEOCODE_ADVISORY_LOCK_ID,))
        try:
            time.sleep(NOMINATIM_MIN_INTERVAL_SECONDS)
            with urllib.request.urlopen(request, timeout=10) as response:
                payload: Any = json.loads(response.read().decode("utf-8"))
        finally:
            connection.execute("select pg_advisory_unlock(%s)", (GEOCODE_ADVISORY_LOCK_ID,))
    finally:
        connection.close()

    if not isinstance(payload, Mapping):
        return None
    return compose_place_label(cast(NominatimReverseResponse, payload))
