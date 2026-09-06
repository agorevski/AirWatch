from __future__ import annotations

import json
from datetime import timedelta

import pytest

from airwatch.cache import build_track_store
from airwatch.cache.memory_store import InMemoryTrackStore
from airwatch.cache.redis_cache import RedisTrackStore
from airwatch.config import RedisConfig


async def _contract_store(backend, monkeypatch, now, ttl_seconds=600):
    if backend == "memory":
        import airwatch.cache.memory_store as module

        monkeypatch.setattr(module, "utcnow", lambda: now[0])
        return InMemoryTrackStore(ttl_seconds=ttl_seconds)

    fakeredis = pytest.importorskip("fakeredis.aioredis")
    import airwatch.cache.redis_cache as module

    monkeypatch.setattr(module, "utcnow", lambda: now[0])
    client = fakeredis.FakeRedis(decode_responses=True)
    return RedisTrackStore(client, ttl_seconds=ttl_seconds)


@pytest.mark.parametrize("backend", ["memory", "redis"])
async def test_track_store_retains_exact_ttl_boundary_without_explicit_prune(
    backend, aircraft_factory, base_time, monkeypatch
):
    now = [base_time + timedelta(seconds=600)]
    store = await _contract_store(backend, monkeypatch, now)
    try:
        await store.add_aircraft(aircraft_factory(timestamp=base_time))
        assert len(await store.get_track("ABC123")) == 1
        assert await store.get_latest("ABC123") is not None
        assert await store.list_active(within_seconds=600) == ["abc123"]

        now[0] += timedelta(microseconds=1)
        assert len(await store.get_track("ABC123")) == 0
        assert await store.get_latest("ABC123") is None
        assert await store.list_active(within_seconds=600) == []
    finally:
        await store.close()


@pytest.mark.parametrize("backend", ["memory", "redis"])
async def test_track_store_large_windows_never_extend_retention(
    backend, aircraft_factory, base_time, monkeypatch
):
    now = [base_time]
    store = await _contract_store(backend, monkeypatch, now)
    try:
        await store.add_aircraft(aircraft_factory(timestamp=base_time))
        now[0] += timedelta(seconds=601)
        assert len(await store.get_track("ABC123", window_seconds=3600)) == 0
        assert await store.list_active(within_seconds=3600) == []
        assert await store.get_latest("ABC123") is None
    finally:
        await store.close()


@pytest.mark.parametrize("backend", ["memory", "redis"])
async def test_track_store_prune_counts_points_not_active_members(
    backend, aircraft_factory, base_time, monkeypatch
):
    now = [base_time + timedelta(seconds=10)]
    store = await _contract_store(backend, monkeypatch, now)
    try:
        await store.add_aircraft(aircraft_factory(timestamp=base_time))
        await store.add_aircraft(
            aircraft_factory(timestamp=base_time + timedelta(seconds=1), latitude=48)
        )
        now[0] += timedelta(seconds=601)
        assert await store.prune() == 2
    finally:
        await store.close()


@pytest.mark.parametrize("backend", ["memory", "redis"])
async def test_track_store_out_of_order_points_remain_chronological_and_latest_is_newest(
    backend, aircraft_factory, base_time, monkeypatch
):
    now = [base_time + timedelta(seconds=10)]
    store = await _contract_store(backend, monkeypatch, now)
    try:
        await store.add_aircraft(
            aircraft_factory(timestamp=base_time + timedelta(seconds=5), latitude=5)
        )
        await store.add_aircraft(
            aircraft_factory(timestamp=base_time + timedelta(seconds=1), latitude=1)
        )

        track = await store.get_track("ABC123")
        assert [point.latitude for point in track.points] == [1, 5]
        latest = await store.get_latest("ABC123")
        assert latest is not None and latest.latitude == 5
    finally:
        await store.close()


async def test_in_memory_track_store_ordering_window_active_latest_and_prune(aircraft_factory, base_time, monkeypatch):
    import airwatch.cache.memory_store as memory_store

    now = base_time + timedelta(minutes=10)
    monkeypatch.setattr(memory_store, "utcnow", lambda: now)
    store = InMemoryTrackStore(ttl_seconds=600)

    await store.add_aircraft(aircraft_factory(icao="ABC123", timestamp=base_time + timedelta(minutes=2), latitude=1, longitude=1))
    await store.add_aircraft(aircraft_factory(icao="ABC123", timestamp=base_time + timedelta(minutes=1), latitude=0, longitude=0))
    await store.add_aircraft(aircraft_factory(icao="ABC123", timestamp=base_time + timedelta(minutes=9), latitude=2, longitude=2))
    await store.add_aircraft(aircraft_factory(icao="OLD999", timestamp=base_time - timedelta(hours=1), latitude=5, longitude=5))

    track = await store.get_track("ABC123")
    assert [p.latitude for p in track.points] == [0, 1, 2]

    recent_track = await store.get_track("abc123", window_seconds=120)
    assert [p.latitude for p in recent_track.points] == [2]

    assert await store.list_active(within_seconds=120) == ["abc123"]
    latest = await store.get_latest("ABC123")
    assert latest is not None
    assert latest.latitude == 2
    assert await store.get_latest("OLD999") is None

    monkeypatch.setattr(memory_store, "utcnow", lambda: now + timedelta(minutes=11))
    assert await store.prune() == 3
    assert await store.get_latest("ABC123") is None


async def test_redis_track_store_with_fakeredis(aircraft_factory, base_time, monkeypatch):
    fakeredis = pytest.importorskip("fakeredis.aioredis")
    import airwatch.cache.redis_cache as redis_cache

    now = base_time + timedelta(minutes=5)
    monkeypatch.setattr(redis_cache, "utcnow", lambda: now)
    client = fakeredis.FakeRedis(decode_responses=True)
    store = RedisTrackStore(client, ttl_seconds=600)

    await store.add_aircraft(aircraft_factory(icao="ABC123", timestamp=base_time, latitude=0, longitude=0))
    await store.add_aircraft(aircraft_factory(icao="ABC123", timestamp=base_time + timedelta(minutes=4), latitude=1, longitude=1))

    track = await store.get_track("ABC123")
    assert [p.latitude for p in track.points] == [0, 1]
    assert await store.list_active(within_seconds=120) == ["abc123"]
    latest = await store.get_latest("abc123")
    assert latest is not None and latest.latitude == 1

    monkeypatch.setattr(redis_cache, "utcnow", lambda: now + timedelta(minutes=11))
    assert await store.prune() >= 1
    assert await store.list_active(within_seconds=600) == []
    await store.close()


async def test_redis_latest_uses_observation_time_and_corrupt_json_raises(
    aircraft_factory, base_time, monkeypatch
):
    fakeredis = pytest.importorskip("fakeredis.aioredis")
    import airwatch.cache.redis_cache as redis_cache

    now = [base_time + timedelta(seconds=590)]
    monkeypatch.setattr(redis_cache, "utcnow", lambda: now[0])
    client = fakeredis.FakeRedis(decode_responses=True)
    store = RedisTrackStore(client, ttl_seconds=600)
    try:
        await store.add_aircraft(aircraft_factory(timestamp=base_time))
        now[0] += timedelta(seconds=11)
        assert await client.exists(store._latest_key("ABC123"))
        assert await store.get_latest("ABC123") is None

        await client.set(store._latest_key("ABC123"), "{invalid")
        with pytest.raises(json.JSONDecodeError):
            await store.get_latest("ABC123")
    finally:
        await store.close()


def test_build_track_store_factory_memory_and_unknown():
    store = build_track_store(RedisConfig(track_ttl_seconds=123), backend="memory")
    assert isinstance(store, InMemoryTrackStore)
    assert store.ttl_seconds == 123
    with pytest.raises(ValueError, match="unsupported"):
        build_track_store(RedisConfig(), backend="unknown")
