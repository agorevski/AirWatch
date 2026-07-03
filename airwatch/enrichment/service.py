"""Composable best-effort aircraft enrichment service."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from airwatch.models import Aircraft

from .classifications import classify
from .faa import FaaRegistry
from .opensky import OpenSkyClient
from .whitelist import Whitelist

if TYPE_CHECKING:
    from airwatch.config import AirWatchConfig

logger = logging.getLogger("airwatch.enrichment")


class EnrichmentService:
    """Apply optional metadata enrichment, classification, and whitelist checks."""

    def __init__(
        self,
        *,
        whitelist: Whitelist | None = None,
        faa: FaaRegistry | None = None,
        opensky: OpenSkyClient | None = None,
    ) -> None:
        self.whitelist = whitelist or Whitelist()
        self.faa = faa or FaaRegistry(enabled=False)
        self.opensky = opensky or OpenSkyClient(enabled=False)
        self._cache: dict[str, dict[str, str]] = {}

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
        if cache_key and cache_key in self._cache:
            metadata = dict(self._cache[cache_key])
        else:
            if aircraft.registration:
                _merge_missing(metadata, await self._safe_faa_registration_lookup(aircraft.registration))
            elif aircraft.icao:
                _merge_missing(metadata, await self._safe_faa_icao_lookup(aircraft.icao))

            if aircraft.icao and (not aircraft.registration or not aircraft.aircraft_type):
                _merge_missing(metadata, await self._safe_opensky_lookup(aircraft.icao))

        registration = aircraft.registration or metadata.get("registration")
        if registration and not metadata.get("type"):
            _merge_missing(metadata, await self._safe_faa_registration_lookup(registration))

        if cache_key:
            self._cache[cache_key] = dict(metadata)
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
