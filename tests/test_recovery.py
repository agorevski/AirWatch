from __future__ import annotations

import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from airwatch import recovery
from airwatch.db.repository import Repository
from airwatch.models import Aircraft, Detection, utcnow
from airwatch.recovery import WriteRecovery


class LostAckPool:
    """Apply conflicts like PostgreSQL, then lose the first response for each table."""

    def __init__(self):
        self.track_keys = set()
        self.detection_ids = {}
        self.calls = []

    async def executemany(self, sql, rows):
        assert 'ON CONFLICT (write_key, "timestamp") DO NOTHING' in sql
        self.calls.append("tracks")
        self.track_keys.update((row[-1], row[-2]) for row in rows)
        if self.calls.count("tracks") == 1:
            raise ConnectionError("lost acknowledgement")

    async def fetchval(self, sql, *args):
        assert "ON CONFLICT (write_key) DO UPDATE" in sql
        self.calls.append("detection")
        row_id = self.detection_ids.setdefault(args[-1], len(self.detection_ids) + 1)
        if self.calls.count("detection") == 1:
            raise TimeoutError
        return row_id


async def test_replay_after_ambiguous_commits_uses_original_snapshots():
    pool = LostAckPool()
    repo = Repository(pool)
    writes = WriteRecovery(repo)
    now = utcnow()
    ac = Aircraft("abc", latitude=1, longitude=2, timestamp=now)
    det = Detection("orbit", "abc", 80, now, now, metadata={"a": [1], "b": 2})
    await writes.insert_tracks([ac, replace(ac, icao="def")])
    await writes.insert_detection(det)
    ac.latitude = 3
    det.metadata["a"].append(2)

    await writes.retry_pending()
    await writes.retry_pending()
    assert pool.calls == ["tracks", "detection", "tracks", "detection"]
    assert len(pool.track_keys) == 2
    assert len(pool.detection_ids) == 1
    assert await repo.insert_detection(replace(det, metadata={"b": 2, "a": [1]})) == 1
    assert await repo.insert_detection(det) == 2
    await repo.insert_tracks([ac])
    assert len(pool.track_keys) == 3


async def test_failed_batch_rotates_and_retry_limit_drops_only_failed_work(monkeypatch, caplog):
    monkeypatch.setattr(recovery, "_MAX_RETRIES", 2)
    repo = AsyncMock(spec=Repository)
    repo.insert_tracks.side_effect = [
        ConnectionError,
        ConnectionError,
        ConnectionError,
        None,
        ConnectionError,
    ]
    writes = WriteRecovery(repo)
    await writes.insert_tracks([Aircraft("abc")])
    await writes.insert_tracks([Aircraft("def")])
    for _ in range(5):
        await writes.retry_pending()
    calls = repo.insert_tracks.await_args_list
    assert [call.args[0][0].icao for call in calls] == ["abc", "def", "abc", "def", "abc"]
    assert "retries exhausted" in caplog.text


async def test_capacity_counts_rows_and_is_released_on_success(monkeypatch, caplog):
    monkeypatch.setattr(recovery, "_MAX_PENDING_ROWS", 2)
    repo = AsyncMock(spec=Repository)
    repo.insert_tracks.side_effect = [ConnectionError, ConnectionError, None, ConnectionError, None]
    writes = WriteRecovery(repo)
    await writes.insert_tracks([Aircraft("abc"), Aircraft("def")])
    await writes.insert_tracks([Aircraft("overflow")])
    await writes.retry_pending()
    await writes.insert_tracks([Aircraft("new")])
    await writes.retry_pending()
    assert "retry queue full" in caplog.text
    calls = repo.insert_tracks.await_args_list
    assert [call.args[0][0].icao for call in calls] == ["abc", "overflow", "abc", "new", "new"]


async def test_timeout_retries_but_external_cancellation_propagates(monkeypatch):
    monkeypatch.setattr(recovery, "_WRITE_TIMEOUT", 0.01)
    repo = AsyncMock(spec=Repository)
    writes = WriteRecovery(repo)

    async def stall(batch):
        await asyncio.Event().wait()

    repo.insert_tracks.side_effect = stall
    await writes.insert_tracks([Aircraft("abc")])
    repo.insert_tracks.side_effect = None
    await writes.retry_pending()
    assert repo.insert_tracks.await_count == 2
    repo.insert_tracks.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await writes.insert_tracks([Aircraft("def")])
