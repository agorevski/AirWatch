import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from shutil import rmtree
from uuid import uuid4

import pytest

from airwatch.history import History, main, snapshot
from airwatch.models import Aircraft, Detection

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)


@pytest.fixture
def archive(monkeypatch):
    monkeypatch.setattr("airwatch.history.utcnow", lambda: NOW)
    path = Path(f".history-{uuid4()}") / "history.sqlite"
    try:
        yield History(path)
    finally:
        rmtree(path.parent)


def test_daily_rollup_handles_retries_out_of_order_and_expiration(archive, monkeypatch):
    earlier = NOW - timedelta(minutes=1)
    observations = [
        Aircraft("ABC", timestamp=NOW, callsign="new", altitude_ft=100),
        Aircraft("abc", timestamp=earlier, callsign="old", altitude_ft=20, ground_speed_kt=40),
    ]
    events = [Detection("hover", "abc", 90, earlier, NOW)]
    for _ in range(2):
        archive.record(observations, events)
    with archive.reader() as db:
        day = db.execute("SELECT * FROM daily").fetchone()
        assert day["samples"] == 2
        assert day["callsign"] == "new"
        assert day["max_speed_kt"] == 40
        assert day["first_seen"] == earlier.timestamp()
        assert (day["min_altitude_ft"], day["max_altitude_ft"]) == (20, 100)
        assert db.execute("SELECT count(*) FROM detections").fetchone()[0] == 1

    for days, count in [(31, 2), (32, 0)]:
        monkeypatch.setattr("airwatch.history.utcnow", lambda days=days: NOW + timedelta(days=days))
        archive.record(observations, events)
        with archive.reader() as db:
            assert db.execute("SELECT count(*) FROM observations").fetchone()[0] == count
            assert db.execute("SELECT count(*) FROM daily").fetchone()[0] == bool(count)
            assert db.execute("SELECT count(*) FROM detections").fetchone()[0] == bool(count)


def test_cli_online_backup_and_restore(archive, monkeypatch):
    path = archive.path
    backup = path.with_suffix(".backup")
    restored = path.with_suffix(".restored")
    with archive.reader() as reader:
        reader.execute("SELECT * FROM daily").fetchall()
        archive.record([Aircraft("abc", timestamp=NOW, latitude=0, longitude=0)], [])
        monkeypatch.setattr(sys, "argv", ["history", "backup", str(path), str(backup)])
        main()
    monkeypatch.setattr(sys, "argv", ["history", "restore", str(backup), str(restored)])
    main()
    points, _ = History(restored).replay("abc", NOW, NOW, 10)
    assert [point.timestamp for point in points] == [NOW]
    with pytest.raises(FileExistsError):
        snapshot(backup, path)


def test_future_version_refused_without_modifying_data(archive):
    archive.record([Aircraft("abc", timestamp=NOW)], [])
    with closing(sqlite3.connect(archive.path)) as db:
        db.execute("PRAGMA user_version=999")
    with pytest.raises(ValueError, match="supported"):
        History(archive.path)
    with archive.reader() as db:
        assert db.execute("SELECT icao FROM observations").fetchone()[0] == "abc"
