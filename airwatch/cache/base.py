"""Abstract track store interface.

The cache layer keeps a rolling window (24h) of track points per aircraft in
Redis. The engine and detectors only depend on this abstract interface, so an
in-memory implementation can be used for tests.
"""

from __future__ import annotations

import abc

from ..models import Aircraft, Track


class TrackStore(abc.ABC):
    """Stores recent aircraft positions and reconstructs tracks.

    Implementations retain observations at or after ``now - ttl_seconds``.
    Query windows may narrow that retained range but never extend it, and
    :meth:`get_latest` returns ``None`` when its observation is older than the
    retention cutoff. Tracks contain one position per normalized ICAO and
    UTC timestamp, oldest first. The last write at a timestamp corrects that
    position; only the newest timestamp supplies the full aircraft state.
    """

    @abc.abstractmethod
    async def add_aircraft(self, aircraft: Aircraft) -> None:
        """Insert or correct an observation (ignored if no position)."""

    async def add_many(self, aircraft: list[Aircraft]) -> None:
        for ac in aircraft:
            await self.add_aircraft(ac)

    @abc.abstractmethod
    async def get_track(self, icao: str, window_seconds: int | None = None) -> Track:
        """Return the reconstructed track for an aircraft within a time window."""

    @abc.abstractmethod
    async def list_active(self, within_seconds: int = 300) -> list[str]:
        """Return ICAOs seen within the given recency window."""

    @abc.abstractmethod
    async def get_latest(self, icao: str) -> Aircraft | None:
        """Return the most recent full Aircraft state for an ICAO, if any."""

    async def get_latest_many(self, icaos: list[str]) -> list[Aircraft | None]:
        """Return :meth:`get_latest` for each ICAO, aligned with the input order."""
        return [await self.get_latest(icao) for icao in icaos]

    async def prune(self) -> int:
        """Remove expired track points and return the number of points removed."""
        return 0

    async def close(self) -> None:
        return None
