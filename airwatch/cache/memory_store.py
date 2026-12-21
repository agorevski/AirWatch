"""In-process flight track store."""

from __future__ import annotations

from bisect import bisect_left
from datetime import UTC, datetime, timedelta

from ..models import Aircraft, Track, TrackPoint, utcnow
from .base import TrackStore


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class InMemoryTrackStore(TrackStore):
    """Stores recent tracks in process memory."""

    def __init__(self, ttl_seconds: int = 24 * 3600) -> None:
        self.ttl_seconds = int(ttl_seconds)
        self._points: dict[str, list[TrackPoint]] = {}
        self._latest: dict[str, Aircraft] = {}

    async def add_aircraft(self, aircraft: Aircraft) -> None:
        """Insert or correct an observed aircraft position."""
        if not aircraft.icao or not aircraft.has_position:
            return

        now = utcnow()
        cutoff = now - timedelta(seconds=self.ttl_seconds)
        latest = Aircraft.from_dict(aircraft.to_dict())
        latest.timestamp = _utc(latest.timestamp)
        if latest.timestamp < cutoff:
            return

        icao = latest.icao
        point = TrackPoint.from_aircraft(latest)
        points = self._points.setdefault(icao, [])
        index = bisect_left(points, point.timestamp, key=lambda p: p.timestamp)
        if index < len(points) and points[index].timestamp == point.timestamp:
            points[index] = point
        else:
            points.insert(index, point)
        if point is points[-1]:
            self._latest[icao] = latest
        self._prune_icao(icao, now=now)

    async def get_track(self, icao: str, window_seconds: int | None = None) -> Track:
        """Return an ICAO track within the requested window."""
        key = icao.strip().lower()
        self._prune_icao(key)
        window = self.ttl_seconds if window_seconds is None else window_seconds
        if window > 0:
            window = min(window, self.ttl_seconds)
        cutoff = utcnow() - timedelta(seconds=window)
        stored = self._points.get(key, [])
        points = stored[bisect_left(stored, cutoff, key=lambda p: p.timestamp):]
        latest = self._latest.get(key)
        return Track(
            icao=key,
            points=points,
            callsign=latest.callsign if latest else None,
            registration=latest.registration if latest else None,
        )

    async def list_active(self, within_seconds: int = 300) -> list[str]:
        """Return ICAOs with a recent position."""
        self.prune_now()
        window = min(within_seconds, self.ttl_seconds) if within_seconds > 0 else within_seconds
        cutoff = utcnow() - timedelta(seconds=window)
        active: list[tuple[datetime, str]] = []
        for icao, points in self._points.items():
            if points and _utc(points[-1].timestamp) >= cutoff:
                active.append((_utc(points[-1].timestamp), icao))
        return [icao for _, icao in sorted(active)]

    async def get_latest(self, icao: str) -> Aircraft | None:
        """Return the most recent full aircraft state."""
        key = icao.strip().lower()
        self._prune_icao(key)
        return self._latest.get(key)

    async def prune(self) -> int:
        """Remove expired track points."""
        return self.prune_now()

    def prune_now(self) -> int:
        """Synchronously remove expired track points."""
        now = utcnow()
        return sum(self._prune_icao(icao, now=now) for icao in list(self._points))

    def _prune_icao(self, icao: str, now: datetime | None = None) -> int:
        points = self._points.get(icao)
        if not points:
            self._points.pop(icao, None)
            self._latest.pop(icao, None)
            return 0

        cutoff = (now or utcnow()) - timedelta(seconds=self.ttl_seconds)
        if points[0].timestamp >= cutoff:
            return 0
        removed = bisect_left(points, cutoff, key=lambda p: p.timestamp)
        if removed < len(points):
            del points[:removed]
        else:
            self._points.pop(icao, None)
            self._latest.pop(icao, None)
        return removed
