import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from airwatch.geo import Geofence
from airwatch.models import Aircraft, Detection
from airwatch.web.insights import Insights, register_insights


@pytest.fixture
def history(monkeypatch):
    now = datetime(2026, 1, 1, 12, tzinfo=UTC)
    monkeypatch.setattr("airwatch.web.insights.utcnow", lambda: now)

    def advance(**kwargs):
        nonlocal now
        now += timedelta(**kwargs)

    path = Path(f".insights-{uuid4()}.sqlite")
    try:
        yield Insights(path), advance
    finally:
        path.unlink(missing_ok=True)


def fleet(lat=42.0):
    return [Aircraft(code, latitude=lat, longitude=-70) for code in ("ABC", "DEF")]


def test_aggregate_persistence_routes_and_visits(history):
    db, advance = history
    fence = Geofence("Home", 42, -70, 1)
    now = datetime.now(UTC)
    hit = Detection("hover", "abc", 80, now, now, geofence_name="Home")
    db.record(fleet(), [hit], [fence])
    advance(seconds=30)
    db.record(fleet(42.04), [], [fence])
    db = Insights(db.path)
    data = db.summary()
    assert data["frequent"] == []
    assert data["routes"] == []
    assert "Home (2 aircraft)" in data["narrative"]
    assert "hover (1)" in data["narrative"]
    assert sum(cell["count"] for cell in data["heat"]) == 4
    assert data["zones"] == [{"name": "Home", "aircraft": 2, "hits": 1}]
    assert data["detections"] == [{"kind": "hover", "hits": 1}]
    assert data["today"] == {"aircraft": 2, "new": 2, "hits": 1}
    advance(minutes=30)
    db.record(fleet()[:1], [], [])
    data = db.summary()
    assert data["frequent"] == [{"icao": "abc", "days": 1, "visits": 2}]
    assert data["hourly"][-1]["count"] == 2
    assert data["routes"] == []
    advance(days=1)
    db.record(fleet(), [], [])
    advance(seconds=30)
    db.record(fleet(42.04)[:1], [], [])
    assert db.summary()["routes"] == [
        {"y": 42, "x": -70, "lat": 42.04, "lon": -70, "count": 3, "aircraft": 2, "days": 2}
    ]


def test_repeated_single_aircraft_and_outage_jumps_are_not_clusters(history):
    db, advance = history
    for _ in range(2):
        db.record(fleet(), [], [])
        advance(seconds=30)
        db.record(fleet(42.04)[:1], [], [])
        advance(minutes=10)
        db.record(fleet(42.04)[1:], [], [])
        advance(days=1)
    assert not db.summary()["routes"]


def test_baseline_excludes_offline_hours_and_deduplicates_visitors(history):
    db, advance = history
    db.record([], [], [])
    for _ in range(2):
        advance(days=1)
        db.record(fleet(), [], [])
    advance(days=1)
    db.record(fleet() + [Aircraft("xyz", latitude=1, longitude=2)], [], [])
    data = db.summary()
    assert data["baseline"]["hours"] == 1  # Saturday is the only prior weekend day.
    assert not data["baseline"]["unusual"]
    assert [d["count"] for d in data["daily"]] == [None, None, None, 0, 2, 2, 3]
    assert data["weekly"][-1]["count"] == 3
    assert data["recurring"][0] == {"icao": "abc", "slot": 12, "days": 3}
    assert [v["icao"] for v in data["first_seen"]] == ["xyz"]
    advance(days=28)
    db.record(fleet(), [], [])
    data = db.summary()
    assert data["today"]["new"] == 2
    assert data["frequent"] == []
    assert not data["baseline"]["unusual"]


def test_hour_uses_matched_elapsed_time_and_prefers_same_weekday(history):
    db, advance = history
    db = Insights(db.path, poll_seconds=600)
    for _ in range(3):
        db.record(fleet()[:1], [], [])
        advance(minutes=15)
        db.record(fleet(), [], [])  # Too late to affect the 5-minute comparison.
        advance(days=1, minutes=-15)
        db.record(fleet(), [], [])  # Friday, not Thursday.
        advance(days=6)
    db.record(fleet() + [Aircraft("xyz", latitude=1, longitude=2)], [], [])
    assert not db.summary()["baseline"]["unusual"]
    advance(minutes=5)
    data = db.summary()
    b = data["baseline"]
    assert b["hours"] == 3 and b["mean"] == 1
    assert b["comparison"] == "same weekday"
    assert b["unusual"] and b["confidence"] == "high"
    assert "unusually high" in data["narrative"]
    advance(minutes=15)
    b = db.summary()["baseline"]
    assert b["coverage"] == pytest.approx(0.5, abs=0.001)
    assert not b["unusual"] and b["confidence"] == "low"


def test_missing_and_overlapping_polls_do_not_inflate_baseline(history):
    db, advance = history
    db.record([], [], [])
    advance(seconds=10)
    db.record([], [], [])
    advance(seconds=90)
    assert db.summary()["baseline"]["coverage"] == pytest.approx(40 / 101, abs=0.001)
    advance(days=1)
    assert db.summary()["baseline"]["hours"] == 0


def test_stale_feed_suppresses_alert_even_with_good_hour_coverage(history):
    db, advance = history
    for _ in range(3):
        for _ in range(11):
            db.record([], [], [])
            advance(seconds=30)
        advance(days=7, seconds=-330)
    for _ in range(10):
        db.record(fleet() + [Aircraft("abc123", latitude=1, longitude=2)], [], [])
        advance(seconds=30)
    assert db.summary()["baseline"]["unusual"]
    advance(seconds=30)
    b = db.summary()["baseline"]
    assert b["coverage"] > 0.8 and b["stale"] and not b["unusual"]


def test_legacy_counts_survive_without_inventing_coverage_or_identities(history):
    db, advance = history
    db.record(fleet(), [], [])
    with closing(sqlite3.connect(db.path)) as conn, conn:
        conn.execute("DROP TABLE poll_spans")
        conn.execute("DROP TABLE crossings")
        conn.execute("INSERT INTO routes SELECT hour-hour%86400,1,2,3,4,99 FROM coverage")
    advance(days=1)
    db = Insights(db.path)
    db.record([], [], [])
    data = db.summary()
    assert data["daily"][-2]["count"] == 2
    assert data["baseline"]["hours"] == 0
    assert data["routes"] == []


def test_insights_api_handles_disabled_and_empty_history(history):
    db, _ = history
    app = FastAPI()
    engine = SimpleNamespace(insights=None)
    register_insights(app, engine)
    with TestClient(app) as client:
        assert client.get("/api/insights").json() == {"enabled": False}
        engine.insights = db
        assert "unknown" in client.get("/api/insights").json()["narrative"]
        assert client.get("/api/insights").json()["hourly"][-1]["count"] is None
        db.record(fleet(), [], [])
        assert client.get("/api/insights").json()["today"]["aircraft"] == 2
