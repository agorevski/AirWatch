"""Composable best-effort aircraft enrichment service."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from airwatch.models import Aircraft

from .classifications import classify
from .faa import FaaRegistry
from .opensky import OpenSkyClient
from .whitelist import Whitelist

if TYPE_CHECKING:
    from airwatch.config import AirWatchConfig

logger = logging.getLogger("airwatch.enrichment")

_CACHE_SECONDS = 60.0
_MAX_CACHE_ENTRIES = 10_000


@dataclass(slots=True)
class _CacheEntry:
    metadata: dict[str, str]
    expires_at: float


class EnrichmentService:
    """Apply optional metadata enrichment, classification, and whitelist checks."""

    def __init__(
        self,
        *,
        whitelist: Whitelist | None = None,
        faa: FaaRegistry | None = None,
        opensky: OpenSkyClient | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.whitelist = whitelist or Whitelist()
        self.faa = faa or FaaRegistry(enabled=False)
        self.opensky = opensky or OpenSkyClient(enabled=False)
        self._clock = clock
        self._cache: dict[str, _CacheEntry] = {}

    @classmethod
    def from_config(cls, cfg: AirWatchConfig) -> EnrichmentService:
        """Build the service from ``AirWatchConfig`` enrichment settings."""
        enrichment = cfg.enrichment or {}
        faa_cfg = _section(enrichment.get("faa"))
        opensky_cfg = _section(enrichment.get("opensky"))
        faa_csv_path = faa_cfg.get("csv_path") or faa_cfg.get("path")
        return cls(
            whitelist=Whitelist.from_config(cfg),
            faa=FaaRegistry(
                csv_path=faa_csv_path,
                enabled=bool(faa_cfg.get("enabled", bool(faa_csv_path))),
            ),
            opensky=OpenSkyClient(enabled=bool(opensky_cfg.get("enabled", False))),
        )

    async def close(self) -> None:
        """Release network resources held by the enrichment clients."""
        await self.opensky.close()

    async def enrich(self, aircraft: Aircraft) -> Aircraft:
        """Fill missing aircraft metadata when optional sources are available."""
        try:
            metadata = await self._metadata_for(aircraft)
            self._apply_metadata(aircraft, metadata)
        except Exception as exc:
            logger.debug("Aircraft enrichment failed for %s: %s", aircraft.icao, exc, exc_info=True)
        return aircraft

    def categories(self, aircraft: Aircraft) -> set[str]:
        """Return static categories for an aircraft, or an empty set on failure."""
        try:
            return classify(aircraft)
        except Exception as exc:
            logger.debug("Aircraft classification failed for %s: %s", aircraft.icao, exc, exc_info=True)
            return set()

    def is_benign(self, aircraft: Aircraft) -> bool:
        """Return true when the aircraft is whitelisted."""
        try:
            return self.whitelist.is_benign(aircraft)
        except Exception as exc:
            logger.debug("Whitelist check failed for %s: %s", aircraft.icao, exc, exc_info=True)
            return False

    async def _metadata_for(self, aircraft: Aircraft) -> dict[str, str]:
        cache_key = (aircraft.icao or "").strip().lower()
        metadata: dict[str, str] = {}
        cacheable = bool(cache_key)
        now = self._clock()
        cached = self._cache.get(cache_key) if cache_key else None
        if cached is not None and now < cached.expires_at:
            cache_hit = True
            metadata = dict(cached.metadata)
        else:
            cache_hit = False
            if aircraft.registration:
                _merge_missing(metadata, await self._safe_faa_registration_lookup(aircraft.registration))
            elif aircraft.icao:
                _merge_missing(metadata, await self._safe_faa_icao_lookup(aircraft.icao))

            if aircraft.icao and (not aircraft.registration or not aircraft.aircraft_type):
                _merge_missing(metadata, await self._safe_opensky_lookup(aircraft.icao))
                # A paused lookup says nothing about this aircraft, so retry it
                # as soon as OpenSky recovers.
                cacheable = cacheable and not self.opensky.cooling_down

        registration = aircraft.registration or metadata.get("registration")
        if registration and not metadata.get("type"):
            _merge_missing(metadata, await self._safe_faa_registration_lookup(registration))

        if cacheable:
            if cache_hit and cached is not None:
                cached.metadata = dict(metadata)
            else:
                self._cache.pop(cache_key, None)
                while len(self._cache) >= _MAX_CACHE_ENTRIES:
                    del self._cache[next(iter(self._cache))]
                self._cache[cache_key] = _CacheEntry(
                    dict(metadata),
                    self._clock() + _CACHE_SECONDS,
                )
        return metadata

    async def _safe_faa_registration_lookup(self, registration: str) -> dict[str, str] | None:
        try:
            return await self.faa.lookup(registration)
        except Exception as exc:
            logger.debug("FAA registration lookup failed for %s: %s", registration, exc, exc_info=True)
            return None

    async def _safe_faa_icao_lookup(self, icao: str) -> dict[str, str] | None:
        try:
            return await self.faa.lookup_icao(icao)
        except Exception as exc:
            logger.debug("FAA ICAO lookup failed for %s: %s", icao, exc, exc_info=True)
            return None

    async def _safe_opensky_lookup(self, icao: str) -> dict[str, str] | None:
        try:
            return await self.opensky.lookup(icao)
        except Exception as exc:
            logger.debug("OpenSky lookup failed for %s: %s", icao, exc, exc_info=True)
            return None

    def _apply_metadata(self, aircraft: Aircraft, metadata: dict[str, str]) -> None:
        if not aircraft.registration and metadata.get("registration"):
            aircraft.registration = metadata["registration"]
        if not aircraft.aircraft_type:
            aircraft_type = metadata.get("type") or metadata.get("aircraft_type")
            if aircraft_type:
                aircraft.aircraft_type = aircraft_type


def _section(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _merge_missing(target: dict[str, str], source: dict[str, str] | None) -> None:
    if not source:
        return
    for key, value in source.items():
        if value and not target.get(key):
            target[key] = value
