"""OpenSky aircraft metadata client."""

from __future__ import annotations

import logging
from typing import Any

try:  # aiohttp is optional at runtime for disabled enrichment.
    import aiohttp
except ImportError:  # pragma: no cover - exercised only when optional deps are absent.
    aiohttp = None  # type: ignore[assignment]

logger = logging.getLogger("airwatch.enrichment")


class OpenSkyClient:
    """Best-effort async client for OpenSky aircraft metadata."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        base_url: str = "https://opensky-network.org/api/metadata/aircraft/icao",
        session: Any | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.enabled = enabled
        self.base_url = base_url.rstrip("/")
        self.session = session
        self.timeout_seconds = timeout_seconds
        self._cache: dict[str, dict[str, str] | None] = {}

    async def lookup(self, icao: str | None) -> dict[str, str] | None:
        """Return OpenSky metadata for an ICAO hex ID, swallowing failures."""
        normalized = (icao or "").strip().lower()
        if not self.enabled or not normalized:
            return None
        if normalized in self._cache:
            cached = self._cache[normalized]
            return dict(cached) if cached else None
        if aiohttp is None:
            logger.debug("OpenSky lookup skipped because aiohttp is unavailable")
            self._cache[normalized] = None
            return None

        try:
            result = await self._fetch(normalized)
        except (TimeoutError, ValueError) as exc:
            logger.debug("OpenSky lookup failed for %s: %s", normalized, exc, exc_info=True)
            result = None
        except Exception as exc:  # aiohttp errors vary by transport and platform.
            logger.debug("OpenSky lookup failed for %s: %s", normalized, exc, exc_info=True)
            result = None

        self._cache[normalized] = result
        return dict(result) if result else None

    async def _fetch(self, icao: str) -> dict[str, str] | None:
        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)  # type: ignore[union-attr]
        if self.session is not None:
            return await self._fetch_with_session(self.session, icao)
        async with aiohttp.ClientSession(timeout=timeout) as session:  # type: ignore[union-attr]
            return await self._fetch_with_session(session, icao)

    async def _fetch_with_session(self, session: Any, icao: str) -> dict[str, str] | None:
        async with session.get(f"{self.base_url}/{icao}") as response:
            if response.status == 404:
                return None
            if response.status >= 400:
                logger.debug("OpenSky metadata returned HTTP %s for %s", response.status, icao)
                return None
            data = await response.json(content_type=None)
        if not isinstance(data, dict):
            return None
        return _extract_metadata(data)


def _extract_metadata(data: dict[str, Any]) -> dict[str, str] | None:
    metadata = {
        "registration": _as_text(data.get("registration")),
        "type": _as_text(data.get("typecode") or data.get("type") or data.get("model")),
        "manufacturer": _as_text(data.get("manufacturername") or data.get("manufacturer")),
        "owner": _as_text(data.get("owner") or data.get("registered_owner")),
    }
    metadata = {key: value for key, value in metadata.items() if value}
    return metadata or None


def _as_text(value: Any) -> str:
    return str(value).strip() if value is not None else ""
