"""Flight track cache layer."""

from __future__ import annotations

from typing import Literal

from .base import TrackStore
from .memory_store import InMemoryTrackStore
from .redis_cache import RedisTrackStore


def build_track_store(
    cfg: object,
    backend: Literal["memory", "redis"] = "memory",
) -> TrackStore:
    """Build a track store from app or Redis config."""
    redis_cfg = getattr(cfg, "redis", cfg)
    ttl_seconds = int(getattr(redis_cfg, "track_ttl_seconds", 24 * 3600))

    if backend == "memory":
        return InMemoryTrackStore(ttl_seconds=ttl_seconds)
    if backend == "redis":
        url = str(getattr(redis_cfg, "url", ""))
        if not url:
            return InMemoryTrackStore(ttl_seconds=ttl_seconds)
        return RedisTrackStore.from_url(url, ttl_seconds=ttl_seconds)
    raise ValueError(f"unsupported track store backend: {backend}")


__all__ = [
    "InMemoryTrackStore",
    "RedisTrackStore",
    "TrackStore",
    "build_track_store",
]
