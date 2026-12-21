"""dump1090/readsb/tar1090 JSON provider."""

from __future__ import annotations

from typing import Any

import aiohttp

from ..models import Aircraft
from .adsbexchange import parse_adsb_aircraft, position_age_limit
from .base import AircraftProvider

DEFAULT_URL = "http://localhost:8080/data/aircraft.json"


class Dump1090Provider(AircraftProvider):
    """Fetch aircraft from a local dump1090/readsb aircraft.json endpoint."""

    name = "dump1090"

    def __init__(self, options: dict[str, Any] | None = None) -> None:
        options = options or {}
        self.url = str(options.get("url") or DEFAULT_URL)
        self.timeout_seconds = float(options.get("timeout_seconds", 10))
        self.max_position_age_seconds = position_age_limit(options)
        # Avoid brotli: some remote tar1090/readsb deployments sit behind a proxy
        # that returns Content-Encoding: br, which fails on environments whose
        # brotli binding has an incompatible decompress() signature.
        self.headers = {
            "Accept": "application/json",
            "Accept-Encoding": "gzip, deflate",
            **dict(options.get("headers") or {}),
        }
        self._session: aiohttp.ClientSession | None = None

    async def get_aircraft(self) -> list[Aircraft]:
        """Return the latest positioned aircraft from aircraft.json."""
        session = await self._get_session()
        async with session.get(self.url, headers=self.headers) as response:
            response.raise_for_status()
            payload = await response.json(content_type=None)
        return parse_adsb_aircraft(
            payload, source=self.name, max_position_age_seconds=self.max_position_age_seconds
        )

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return self._session
