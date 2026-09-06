"""Redis-backed flight track store."""

from __future__ import annotations

import inspect
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import redis.asyncio as redis

from ..models import Aircraft, Track, TrackPoint, utcnow
from .base import TrackStore


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _text(value: str | bytes) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return value


class RedisTrackStore(TrackStore):
    """Stores recent tracks in Redis sorted sets."""

    active_key = "aw:active"

    def __init__(self, client: Any, ttl_seconds: int = 24 * 3600) -> None:
        self._client = client
        self.ttl_seconds = int(ttl_seconds)

    @classmethod
    def from_url(cls, url: str, ttl_seconds: int = 24 * 3600) -> RedisTrackStore:
        """Build a Redis store from a Redis URL."""
        return cls(redis.Redis.from_url(url, decode_responses=True), ttl_seconds)

    async def add_aircraft(self, aircraft: Aircraft) -> None:
        """Append an observed aircraft position."""
        if not aircraft.icao or not aircraft.has_position:
            return

        now = utcnow()
        cutoff = (now - timedelta(seconds=self.ttl_seconds)).timestamp()
        latest = Aircraft.from_dict(aircraft.to_dict())
        latest.timestamp = _utc(latest.timestamp)
        score = latest.timestamp.timestamp()
        if score < cutoff:
            return

        icao = latest.icao
        track_key = self._track_key(icao)
        latest_key = self._latest_key(icao)
        point = TrackPoint.from_aircraft(latest)
        point.timestamp = _utc(point.timestamp)

        await self._client.zadd(track_key, {json.dumps(point.to_dict()): score})
        current_score = await self._client.zscore(self.active_key, icao)
        if current_score is None or score >= float(current_score):
            await self._client.set(latest_key, json.dumps(latest.to_dict()))
            await self._client.zadd(self.active_key, {icao: score})

        await self._client.expire(track_key, self.ttl_seconds)
        await self._client.expire(latest_key, self.ttl_seconds)
        await self._client.expire(self.active_key, self.ttl_seconds)
        exclusive_cutoff = f"({cutoff}"
        await self._client.zremrangebyscore(track_key, "-inf", exclusive_cutoff)
        await self._client.zremrangebyscore(self.active_key, "-inf", exclusive_cutoff)

    async def get_track(self, icao: str, window_seconds: int | None = None) -> Track:
        """Return an ICAO track within the requested window."""
        key = icao.strip().lower()
        window = self.ttl_seconds if window_seconds is None else window_seconds
        if window > 0:
            window = min(window, self.ttl_seconds)
        cutoff = (utcnow() - timedelta(seconds=window)).timestamp()
        raw_points = await self._client.zrangebyscore(self._track_key(key), cutoff, "+inf")
        points = [TrackPoint.from_dict(json.loads(_text(p))) for p in raw_points]
        latest = await self.get_latest(key)
        return Track(
            icao=key,
            points=points,
            callsign=latest.callsign if latest else None,
            registration=latest.registration if latest else None,
        )

    async def list_active(self, within_seconds: int = 300) -> list[str]:
        """Return ICAOs with a recent position."""
        window = min(within_seconds, self.ttl_seconds) if within_seconds > 0 else within_seconds
        cutoff = (utcnow() - timedelta(seconds=window)).timestamp()
        raw_icaos = await self._client.zrangebyscore(self.active_key, cutoff, "+inf")
        return [_text(icao) for icao in raw_icaos]

    async def get_latest(self, icao: str) -> Aircraft | None:
        """Return the most recent full aircraft state."""
        raw = await self._client.get(self._latest_key(icao.strip().lower()))
        if raw is None:
            return None
        latest = Aircraft.from_dict(json.loads(_text(raw)))
        latest.timestamp = _utc(latest.timestamp)
        cutoff = utcnow() - timedelta(seconds=self.ttl_seconds)
        return latest if latest.timestamp >= cutoff else None

    async def prune(self) -> int:
        """Remove expired track points and inactive ICAOs."""
        cutoff = (utcnow() - timedelta(seconds=self.ttl_seconds)).timestamp()
        exclusive_cutoff = f"({cutoff}"
        await self._client.zremrangebyscore(self.active_key, "-inf", exclusive_cutoff)
        removed = 0
        async for key in self._client.scan_iter(match="aw:track:*"):
            track_key = _text(key)
            removed += int(
                await self._client.zremrangebyscore(track_key, "-inf", exclusive_cutoff)
            )
            if int(await self._client.zcard(track_key)) == 0:
                await self._client.delete(track_key)
        return removed

    async def close(self) -> None:
        """Close the Redis client."""
        close = getattr(self._client, "aclose", None) or getattr(self._client, "close", None)
        if close is None:
            return
        result = close()
        if inspect.isawaitable(result):
            await result

    @staticmethod
    def _track_key(icao: str) -> str:
        return f"aw:track:{icao.strip().lower()}"

    @staticmethod
    def _latest_key(icao: str) -> str:
        return f"aw:latest:{icao.strip().lower()}"
