from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from airwatch.cache.memory_store import InMemoryTrackStore
from airwatch.db.repository import Repository
from airwatch.history import History
from airwatch.models import Aircraft, Detection, TrackPoint, utcnow
from airwatch.web.tracks import register_tracks


@pytest.fixture
def history():
    engine = SimpleNamespace(store=InMemoryTrackStore(), repository=None, recent_detections=[])
    app = FastAPI()
    register_tracks(app, engine)
    with TestClient(app) as client:
        yield engine, client


async def test_history_includes_boundaries_and_only_matching_detections(history):
    engine, client = history
    end = utcnow() - timedelta(hours=1)
    for offset in (1, 0, -60, -61):
        ts = end + timedelta(seconds=offset)
        await engine.store.add_aircraft(
            Aircraft("abc123", latitude=48, longitude=-122, timestamp=ts, altitude_ft=100 + offset)
        )
        engine.recent_detections.append(Detection("hover", "abc123", 85, ts, ts))
    engine.recent_detections.append(Detection("dwell", "abcdef", 95, end, end))
    response = client.get("/api/tracks/ABC123", params={"minutes": 1, "end": end.isoformat()})
    assert response.status_code == 200
    data = response.json()
    assert [p["altitude_ft"] for p in data["points"]] == [40, 100]
    assert [d["type"] for d in data["detections"]] == ["hover", "hover"]
    assert client.get("/api/tracks/abc123", params={"minutes": 10}).json()["points"] == []


async def test_archive_merged_with_cache_corrections(history):
    engine, client = history
    end = utcnow() - timedelta(minutes=1)
    start = end - timedelta(hours=1)
    cached = Aircraft("abc123", latitude=47, longitude=-123, altitude_ft=900, timestamp=end)
    await engine.store.add_aircraft(cached)
    archived = TrackPoint.from_aircraft(cached).to_dict()
    archived.update(timestamp=end, altitude_ft=800)
    event = dict(detection_type="hover", last_seen=end, confidence=90, latitude=47, longitude=-123)
    pool = AsyncMock()
    pool.fetch.side_effect = [[archived, dict(archived, timestamp=start)], [event]]
    engine.repository = Repository(pool)
    engine.recent_detections.append(Detection("hover", "abc123", 90, start, end, latitude=47))
    data = client.get("/api/tracks/abc123", params={"end": end.isoformat()}).json()
    assert pool.fetch.await_args_list[0].args[1:] == ("abc123", start, end)
    assert not data["partial"]
    assert [p["altitude_ft"] for p in data["points"]] == [800, 900]
    assert len(data["detections"]) == 1


async def test_archive_failure_preserves_cached_history(history):
    engine, client = history
    pool = AsyncMock()
    pool.fetch.side_effect = ConnectionError
    engine.repository = Repository(pool)
    await engine.store.add_aircraft(Aircraft("abc123", latitude=0, longitude=0))
    response = client.get("/api/tracks/abc123")
    assert response.json()["partial"]
    assert len(response.json()["points"]) == 1
    engine.store = AsyncMock()
    engine.store.get_track.side_effect = ConnectionError
    assert client.get("/api/tracks/abc123").status_code == 503


async def test_archive_replays_expired_points_when_store_is_down(history):
    engine, client = history
    end = utcnow() - timedelta(days=7)
    engine.store = AsyncMock()
    engine.store.get_track.side_effect = ConnectionError
    pool = AsyncMock()
    pool.fetch.side_effect = [
        [{"latitude": 48, "longitude": -122, "timestamp": end, "heading": float("nan")}],
        [],
    ]
    engine.repository = Repository(pool)
    data = client.get("/api/tracks/abc123", params={"end": end.isoformat()}).json()
    assert data["partial"]
    assert data["points"][0]["heading"] is None


def test_local_history_replays_after_restart_without_cache_or_postgres(history):
    engine, client = history
    end = utcnow() - timedelta(days=7)
    path = Path(f".tracks-{uuid4()}.sqlite")
    try:
        History(path).record(
            [Aircraft("abc123", latitude=48, longitude=-122, timestamp=end)],
            [Detection("hover", "abc123", 85, end, end)],
        )
        engine.history = History(path)
        engine.store = AsyncMock()
        engine.store.get_track.side_effect = ConnectionError
        data = client.get("/api/tracks/abc123", params={"end": end.isoformat()}).json()
        assert data["partial"]
        assert [p["latitude"] for p in data["points"]] == [48]
        assert [d["type"] for d in data["detections"]] == ["hover"]
    finally:
        for suffix in ("", "-wal", "-shm"):
            Path(f"{path}{suffix}").unlink(missing_ok=True)


async def test_simulation_clock_only_advances_unpinned_window(history):
    engine, client = history
    now = utcnow()
    for offset in (0, 30):
        await engine.store.add_aircraft(
            Aircraft("abc123", latitude=0, longitude=0, timestamp=now + timedelta(seconds=offset))
        )
    assert len(client.get("/api/tracks/abc123").json()["points"]) == 2
    pinned = client.get("/api/tracks/abc123", params={"end": now.isoformat()})
    assert len(pinned.json()["points"]) == 1


@pytest.mark.parametrize("params", [{"minutes": 0}, {"minutes": 1441}, {"end": "2025-01-01"}])
def test_invalid_windows_rejected(history, params):
    _, client = history
    assert client.get("/api/tracks/abc123", params=params).status_code == 422


def test_live_replay_pauses_while_hidden_and_refreshes_when_visible():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.clock.install()
        page.set_content('<div id="replay" hidden></div>')
        page.evaluate("""() => {
            window.requests = 0;
            window.fetch = async () => {
                requests++;
                return {ok: true, json: async () => ({
                    end: new Date().toISOString(), points: [], detections: [], partial: false})};
            };
            const layer = {addTo() { return layer; }, clearLayers() {}, remove() {}};
            window.L = {layerGroup: () => layer};
            window.setHidden = value => {
                Object.defineProperty(document, 'hidden', {value, configurable: true});
                document.dispatchEvent(new Event('visibilitychange'));
            };
        }""")
        page.add_script_tag(path=Path("airwatch/web/replay.js"))
        page.evaluate("initReplay({on(){}, off(){}, closePopup(){}}); showTrack('abc123')")

        def requests_after(ms):
            page.clock.run_for(ms)
            return page.evaluate("requests")

        assert requests_after(15000) == 2
        page.evaluate("setHidden(true)")
        assert requests_after(60000) == 2
        page.evaluate("setHidden(false)")
        assert requests_after(0) == 3
        # A brief switch away does not refresh before the next one is due.
        page.evaluate("setHidden(true); setHidden(false)")
        assert requests_after(14000) == 3
        assert requests_after(1000) == 4
        # Closing the replay drops a refresh that came due while hidden.
        page.evaluate("setHidden(true)")
        assert requests_after(15000) == 4
        page.evaluate("showTrack(null); setHidden(false)")
        assert requests_after(15000) == 4
        browser.close()
