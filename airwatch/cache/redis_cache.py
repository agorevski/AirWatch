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
        """Insert or correct an observed aircraft position atomically."""
        if not aircraft.icao or not aircraft.has_position:
            return

        latest = Aircraft.from_dict(aircraft.to_dict())
        latest.timestamp = _utc(latest.timestamp)
        score = latest.timestamp.timestamp()
        ttl = timedelta(seconds=self.ttl_seconds)
        if latest.timestamp < utcnow() - ttl:
            return

        icao = latest.icao
        track_key = self._track_key(icao)
        latest_key = self._latest_key(icao)
        point = json.dumps(TrackPoint.from_aircraft(latest).to_dict())

        async def update(pipe: Any) -> None:
            newest = await pipe.zrange(track_key, -1, -1, withscores=True)
            cutoff = (utcnow() - ttl).timestamp()
            pipe.multi()
            if score < cutoff:
                return
            pipe.zremrangebyscore(track_key, score, score)
            pipe.zadd(track_key, {point: score})
            if not newest or score >= newest[0][1]:
                pipe.set(latest_key, json.dumps(latest.to_dict()))
                pipe.zadd(self.active_key, {icao: score})
            for key in (track_key, latest_key, self.active_key):
                pipe.expire(key, self.ttl_seconds)
            exclusive_cutoff = f"({cutoff}"
            pipe.zremrangebyscore(track_key, "-inf", exclusive_cutoff)
            pipe.zremrangebyscore(self.active_key, "-inf", exclusive_cutoff)

        # WATCH only this track so unrelated aircraft don't force retries.
        await self._client.transaction(update, track_key)

    async def get_track(self, icao: str, window_seconds: int | None = None) -> Track:
        """Return an ICAO track within the requested window."""
        key = icao.strip().lower()
        window = self.ttl_seconds if window_seconds is None else window_seconds
        if window > 0:
            window = min(window, self.ttl_seconds)
        now = utcnow()
        cutoff = (now - timedelta(seconds=window)).timestamp()
        async with self._client.pipeline(transaction=True) as pipe:
            pipe.zrangebyscore(self._track_key(key), cutoff, "+inf")
            pipe.get(self._latest_key(key))
            raw_points, raw_latest = await pipe.execute()
        points = [TrackPoint.from_dict(json.loads(_text(p))) for p in raw_points]
        latest = self._decode_latest(raw_latest, now)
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
        return self._decode_latest(raw, utcnow())

    async def get_latest_many(self, icaos: list[str]) -> list[Aircraft | None]:
        """Return the latest state for each ICAO in one round trip."""
        if not icaos:
            return []
        raws = await self._client.mget([self._latest_key(icao) for icao in icaos])
        now = utcnow()
        return [self._decode_latest(raw, now) for raw in raws]

    def _decode_latest(self, raw: str | bytes | None, now: datetime) -> Aircraft | None:
        if raw is None:
            return None
        latest = Aircraft.from_dict(json.loads(_text(raw)))
        latest.timestamp = _utc(latest.timestamp)
        cutoff = now - timedelta(seconds=self.ttl_seconds)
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
