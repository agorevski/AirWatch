"""ADSBExchange-style HTTP provider."""

from __future__ import annotations

import math
from typing import Any
from urllib.parse import urlparse

import aiohttp

from ..models import Aircraft, utcnow
from .base import AircraftProvider, ProviderPayloadError

DEFAULT_BASE_URL = "https://adsbexchange-com1.p.rapidapi.com/v2"


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _to_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, str) and value.strip().lower() == "ground":
        return 0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(round(number)) if math.isfinite(number) else None


def _payload_aircraft(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        raise ProviderPayloadError(
            "expected an aircraft array or an object containing an aircraft array"
        )
    if "ac" in payload:
        aircraft = payload["ac"]
        if isinstance(aircraft, list):
            return aircraft
        raise ProviderPayloadError("expected 'ac' to contain an aircraft array")
    if "aircraft" in payload:
        aircraft = payload["aircraft"]
        if isinstance(aircraft, list):
            return aircraft
        raise ProviderPayloadError("expected 'aircraft' to contain an aircraft array")
    raise ProviderPayloadError("expected an object containing 'ac' or 'aircraft' array")


def _parse_aircraft(raw: Any, *, source: str, require_position: bool) -> Aircraft | None:
    if not isinstance(raw, dict):
        return None
    icao = _clean_str(raw.get("hex") or raw.get("icao"))
    if not icao:
        return None

    lat = _to_float(raw.get("lat", raw.get("latitude")))
    lon = _to_float(raw.get("lon", raw.get("longitude")))
    if require_position and (lat is None or lon is None):
        return None

    return Aircraft(
        icao=icao,
        callsign=_clean_str(raw.get("flight") or raw.get("callsign")),
        registration=_clean_str(raw.get("r") or raw.get("registration")),
        latitude=lat,
        longitude=lon,
        altitude_ft=_to_int(raw.get("alt_baro", raw.get("altitude_ft"))),
        ground_speed_kt=_to_float(raw.get("gs", raw.get("ground_speed_kt"))),
        heading=_to_float(raw.get("track", raw.get("heading"))),
        vertical_rate=_to_int(raw.get("baro_rate", raw.get("vertical_rate"))),
        aircraft_type=_clean_str(raw.get("t") or raw.get("aircraft_type")),
        source=source,
        timestamp=utcnow(),
    )


def parse_adsb_aircraft(payload: Any, *, source: str, require_position: bool = True) -> list[Aircraft]:
    """Parse a valid ADS-B envelope, skipping invalid individual aircraft rows."""
    return [
        aircraft
        for raw in _payload_aircraft(payload)
        if (aircraft := _parse_aircraft(raw, source=source, require_position=require_position))
        is not None
    ]


class AdsbExchangeProvider(AircraftProvider):
    """Fetch aircraft from an ADSBExchange-compatible JSON API."""

    name = "adsbexchange"

    def __init__(self, options: dict[str, Any] | None = None) -> None:
        options = options or {}
        self.base_url = str(options.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.api_key = str(options.get("api_key") or "").strip()
        self.lat = _to_float(options.get("lat"))
        self.lon = _to_float(options.get("lon"))
        self.radius_nm = _to_float(options.get("radius_nm"))
        self.timeout_seconds = float(options.get("timeout_seconds", 15))
        # Only advertise encodings aiohttp can reliably decode. Some public ADS-B
        # hosts return Content-Encoding: br when brotli is offered, which fails on
        # environments whose brotli binding has an incompatible decompress() signature.
        # User-supplied headers still win via the trailing spread.
        self.headers = {
            "Accept": "application/json",
            "Accept-Encoding": "gzip, deflate",
            **dict(options.get("headers") or {}),
        }
        if self.api_key:
            self.headers.setdefault("X-RapidAPI-Key", self.api_key)
            self.headers.setdefault("api-auth", self.api_key)
            host = options.get("rapidapi_host") or urlparse(self.base_url).netloc
            if host:
                self.headers.setdefault("X-RapidAPI-Host", str(host))
        self._session: aiohttp.ClientSession | None = None

    async def get_aircraft(self) -> list[Aircraft]:
        """Return the latest positioned aircraft from the configured endpoint."""
        session = await self._get_session()
        async with session.get(self._url(), headers=self.headers) as response:
            response.raise_for_status()
            payload = await response.json(content_type=None)
        return parse_adsb_aircraft(payload, source=self.name, require_position=True)

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return self._session

    def _url(self) -> str:
        if "{lat}" in self.base_url or "{lon}" in self.base_url or "{radius_nm}" in self.base_url:
            return self.base_url.format(lat=self.lat, lon=self.lon, radius_nm=self.radius_nm)
        if self.lat is None or self.lon is None or self.radius_nm is None:
            return self.base_url
        return f"{self.base_url}/lat/{self.lat:g}/lon/{self.lon:g}/dist/{self.radius_nm:g}/"
