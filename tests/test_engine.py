from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import airwatch.engine as engine_module
from airwatch.cache.memory_store import InMemoryTrackStore
from airwatch.config import config_from_dict
from airwatch.detectors import build_detectors
from airwatch.detectors.base import Detector
from airwatch.engine import DetectionEngine
from airwatch.geo import Geofence
from airwatch.models import Track
from airwatch.notifications.base import NullNotifier
from airwatch.notifications.suppression import AlertSuppressor
from airwatch.providers.base import ProviderPayloadError
from airwatch.providers.mock import MockProvider
from tests.conftest import make_detection


async def test_engine_process_once_repeatedly_produces_detections_and_notifies(center):
    cfg = config_from_dict(
        {
            "provider": {"type": "mock", "poll_interval_seconds": 30, "scenario": "synthetic"},
            "geofences": [{"name": "Home", "lat": center[0], "lon": center[1], "radius_miles": 10}],
            "detectors": {
                "repeated_passes": True,
                "circular_orbit": True,
                "racetrack": True,
                "hover": True,
                "low_altitude": True,
                "long_dwell": True,
                "night_activity": True,
                "unknown_aircraft": True,
            },
            "detector_options": {
                "circular_orbit": {"max_radius_miles": 4.0, "min_coverage_degrees": 270},
                "hover": {"min_duration_minutes": 20},
                "long_dwell": {"thresholds_minutes": [30, 60, 120]},
            },
        }
    )
    notifier = NullNotifier()
    engine = DetectionEngine(
        cfg,
        provider=MockProvider(cfg.provider.options | {"poll_interval_seconds": cfg.provider.poll_interval_seconds}),
        store=InMemoryTrackStore(ttl_seconds=24 * 3600),
        detectors=build_detectors(cfg.detectors, cfg.detector_options),
        notifier=notifier,
        repository=None,
        map_renderer=None,
    )

    all_detections = []
    for _ in range(60):
        all_detections.extend(await engine.process_once())

    types = {det.detection_type for det in all_detections}
    assert all_detections
    assert "unknown_aircraft" in types
    assert "circular_orbit" in types
    assert notifier.sent == engine.recent_detections
    assert len(notifier.sent) == len(all_detections)


async def test_engine_detect_returns_empty_on_empty_store(center):
    cfg = config_from_dict(
        {
            "geofences": [{"name": "Home", "lat": center[0], "lon": center[1], "radius_miles": 10}],
            "detectors": {"unknown_aircraft": True},
        }
    )
    engine = DetectionEngine(
        cfg,
        provider=MockProvider({"scenario": "synthetic"}),
        store=InMemoryTrackStore(),
        detectors=build_detectors(cfg.detectors, cfg.detector_options),
        notifier=NullNotifier(),
        geofences=cfg.geofences,
    )
    assert await engine.detect() == []


async def test_engine_forwards_detector_specific_gap_options(center):
    class CaptureDetector(Detector):
        name = "long_dwell"
        min_points = 1

        def __init__(self):
            self.seen_options = None

        def evaluate(self, ctx):
            self.seen_options = ctx.options
            return []

    class Store:
        async def list_active(self, within_seconds):
            return ["abc123"]

        async def get_track(self, icao, window_seconds=None):
            return Track(
                icao=icao,
                points=[
                    SimpleNamespace(
                        latitude=center[0],
                        longitude=center[1],
                        timestamp=None,
                    )
                ],
            )

    cfg = config_from_dict(
        {
            "geofences": [
                {"name": "Home", "lat": center[0], "lon": center[1], "radius_miles": 10}
            ],
            "detectors": {"long_dwell": True},
            "detector_options": {
                "long_dwell": {"max_observation_gap_seconds": 120}
            },
        }
    )
    detector = CaptureDetector()
    engine = DetectionEngine(
        cfg,
        provider=MockProvider({"scenario": "synthetic"}),
        store=Store(),
        detectors=[detector],
        notifier=NullNotifier(),
    )
    assert await engine.detect() == []
    assert detector.seen_options == {"max_observation_gap_seconds": 120}


async def test_engine_provider_payload_failure_aborts_only_that_cycle(
    aircraft_factory, base_time, center, monkeypatch
):
    import airwatch.cache.memory_store as memory_store

    monkeypatch.setattr(memory_store, "utcnow", lambda: base_time)

    class FlakyProvider:
        def __init__(self):
            self.calls = 0

        async def get_aircraft(self):
            self.calls += 1
            if self.calls == 1:
                raise ProviderPayloadError("expected an aircraft array")
            return [aircraft_factory(timestamp=base_time)]

    class StoreSpy(InMemoryTrackStore):
        def __init__(self):
            super().__init__()
            self.add_calls = 0
            self.active_calls = 0

        async def add_aircraft(self, aircraft):
            self.add_calls += 1
            await super().add_aircraft(aircraft)

        async def list_active(self, within_seconds=300):
            self.active_calls += 1
            return await super().list_active(within_seconds)

    class DetectorSpy:
        name = "spy"

        def __init__(self):
            self.calls = 0

        def run(self, context):
            self.calls += 1
            return []

    cfg = config_from_dict(
        {
            "geofences": [
                {"name": "Home", "lat": center[0], "lon": center[1], "radius_miles": 10}
            ]
        }
    )
    store = StoreSpy()
    cached = aircraft_factory(icao="CACHED", timestamp=base_time)
    await store.add_aircraft(cached)
    store.add_calls = 0
    detector = DetectorSpy()
    notifier = NullNotifier()
    engine = DetectionEngine(
        cfg,
        provider=FlakyProvider(),
        store=store,
        detectors=[detector],
        notifier=notifier,
    )

    with pytest.raises(ProviderPayloadError):
        await engine.process_once()

    assert store.add_calls == store.active_calls == detector.calls == 0
    assert notifier.sent == []
    assert await store.get_latest("cached") is not None

    assert await engine.process_once() == []
    assert store.add_calls == 1
    assert store.active_calls == 1
    assert detector.calls >= 1
    assert notifier.sent == []
    assert list(engine.poll_results) == [False, True]
    assert not engine.poll_failed
    assert engine.poll_latency_ms is not None


async def test_live_scheduler_drains_archive_before_shutdown(aircraft_factory):
    provider = AsyncMock(retry_after_seconds=0.0)
    observation = aircraft_factory()
    engine = DetectionEngine(
        config_from_dict({}), provider, InMemoryTrackStore(), [], NullNotifier()
    )

    async def final_poll():
        engine.stop()
        return [observation]

    provider.get_aircraft.side_effect = final_poll
    engine.history = Mock()
    engine.insights = Mock()
    engine.history.record.side_effect = OSError("archive offline")
    await asyncio.wait_for(engine.run_forever(), timeout=3)
    engine.history.record.assert_called_once_with([observation], [])
    engine.insights.record.assert_called_once_with([observation], [], [])


class RecordingNotifier(NullNotifier):
    """Suppresses like the real sinks and lets tests script digest delivery."""

    def __init__(self, suppressor=None):
        super().__init__()
        self.suppressor = suppressor or AlertSuppressor()
        self.images = []
        self.digests = []
        self.on_digest = lambda: True

    def wants(self, detection):
        return not self.suppressor.is_suppressed(detection)

    async def send_detection(self, detection, image_png=None):
        if not self.suppressor.should_send(detection):
            return False
        self.suppressor.record(detection)
        self.images.append(image_png)
        return True

    async def send_digest(self, text, image_png=None):
        self.digests.append(text)
        return self.on_digest()


def _engine(notifier, **kwargs):
    kwargs.setdefault("provider", AsyncMock(retry_after_seconds=0.0))
    kwargs.setdefault("store", InMemoryTrackStore())
    return DetectionEngine(config_from_dict({}), detectors=[], notifier=notifier, **kwargs)


async def test_dispatch_renders_once_but_persists_every_same_key_detection():
    render = Mock(return_value=b"png")
    repository = AsyncMock()
    notifier = RecordingNotifier()
    engine = _engine(notifier, map_renderer=render, repository=repository)

    assert await engine.dispatch([make_detection(), make_detection()]) == 1
    assert await engine.dispatch([make_detection()]) == 0
    assert render.call_count == 1
    assert notifier.images == [b"png"]
    assert repository.insert_detection.await_count == 3


async def test_dispatch_null_notifier_accepts_without_rendering():
    render = Mock(return_value=b"png")
    notifier = NullNotifier()
    engine = _engine(notifier, map_renderer=render)

    assert await engine.dispatch([make_detection()]) == 1
    assert len(notifier.sent) == 1
    render.assert_not_called()


async def test_dispatch_still_alerts_with_image_when_wants_raises():
    notifier = RecordingNotifier()
    notifier.wants = Mock(side_effect=RuntimeError("broken"))
    engine = _engine(notifier, map_renderer=Mock(return_value=b"png"))

    assert await engine.dispatch([make_detection()]) == 1
    assert notifier.images == [b"png"]


@pytest.mark.parametrize("failure", [False, OSError("offline")])
async def test_failed_digest_keeps_state_and_success_keeps_arrivals_during_send(failure):
    notifier = RecordingNotifier()
    engine = _engine(notifier)
    engine.recent_detections.append(make_detection())
    engine._new_icaos = {"aaa111"}

    def fail():
        if isinstance(failure, Exception):
            raise failure
        return failure

    notifier.on_digest = fail
    assert await engine._emit_digest() is False

    def succeed_while_polling():
        engine._new_icaos.add("bbb222")
        return True

    notifier.on_digest = succeed_while_polling
    assert await engine._emit_digest() is True
    assert notifier.digests[0] == notifier.digests[1]
    assert "AAA111" in notifier.digests[1]
    assert "Total detections: **1**" in notifier.digests[1]

    assert await engine._emit_digest() is True
    assert "BBB222" in notifier.digests[2]
    assert "AAA111" not in notifier.digests[2]
    assert "Total detections: **0**" in notifier.digests[2]


async def test_unsent_new_aircraft_stay_bounded_but_fully_counted(monkeypatch, aircraft_factory):
    monkeypatch.setattr(engine_module, "_MAX_NEW_ICAOS", 2)
    notifier = RecordingNotifier()
    engine = _engine(notifier)
    engine.provider.get_aircraft.return_value = [
        aircraft_factory(icao=f"abc00{i}") for i in range(5)
    ]
    await engine.ingest()
    assert len(engine._new_icaos) == 2

    assert await engine._emit_digest() is True
    assert "New aircraft observed: **5**" in notifier.digests[0]
    assert await engine._emit_digest() is True
    assert "New aircraft observed: none" in notifier.digests[1]


async def test_failed_digest_is_retried_only_after_backoff(monkeypatch):
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(engine_module, "monotonic", lambda: clock.now)
    monkeypatch.setattr(engine_module, "utcnow", lambda: datetime(2026, 1, 1, 23, tzinfo=UTC))
    notifier = RecordingNotifier()
    notifier.on_digest = lambda: False
    engine = _engine(notifier)
    queue = asyncio.Queue()
    task = asyncio.create_task(engine._publisher(queue))

    async def batch():
        await queue.put(([], []))
        while not queue.empty():
            await asyncio.sleep(0)
        await asyncio.sleep(0)
        return len(notifier.digests)

    assert [await batch() for _ in range(3)] == [1, 1, 1]
    clock.now += engine_module._DIGEST_RETRY_SECONDS
    notifier.on_digest = lambda: True
    assert await batch() == 2
    clock.now += engine_module._DIGEST_RETRY_SECONDS
    assert await batch() == 2
    await queue.put(None)
    await task


async def test_prune_runs_hourly_and_retries_failures_sooner(monkeypatch, caplog):
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(engine_module, "monotonic", lambda: clock.now)
    store = AsyncMock()
    engine = _engine(NullNotifier(), store=store)

    async def prune_after(seconds):
        clock.now += seconds
        await engine._prune_if_due()
        return store.prune.await_count

    assert await prune_after(0) == 1
    assert await prune_after(3599) == 1
    store.prune.side_effect = OSError("redis offline")
    assert await prune_after(1) == 2
    assert "track store prune failed" in caplog.text
    assert await prune_after(299) == 2
    store.prune.side_effect = None
    assert await prune_after(1) == 3
    assert await prune_after(3599) == 3


async def test_geofence_added_during_evaluation_applies_to_the_next_one(center):
    first = Geofence("First", center_lat=center[0], center_lon=center[1], radius_miles=5)
    second = Geofence("Second", center_lat=center[0], center_lon=center[1], radius_miles=5)
    engine = _engine(NullNotifier(), geofences=[first])
    seen = []

    def run(ctx):
        seen.append(ctx.geofence.name)
        if len(seen) == 1:
            engine.add_geofence(second)
        return []

    engine.detectors = [SimpleNamespace(name="spy", run=run)]
    track = Track(icao="abc123", points=[])
    track.points.append(SimpleNamespace(latitude=center[0], longitude=center[1]))

    engine._evaluate(track, 22, 6)
    assert seen == ["First"]
    engine._evaluate(track, 22, 6)
    assert seen == ["First", "First", "Second"]


@pytest.mark.parametrize("failure", [None, OSError("database offline")])
async def test_retention_deletes_expired_rows_while_running(failure):
    repository = AsyncMock()
    called = asyncio.Event()

    async def delete(cutoff):
        called.set()
        if failure:
            raise failure
        return 1, 2

    repository.delete_older_than.side_effect = delete
    provider = AsyncMock(retry_after_seconds=0.0)

    async def final_poll():
        await called.wait()
        engine.stop()
        return []

    provider.get_aircraft.side_effect = final_poll
    engine = DetectionEngine(
        config_from_dict({"database": {"retention_days": 30}}),
        provider,
        InMemoryTrackStore(),
        [],
        NullNotifier(),
        repository=repository,
    )
    await asyncio.wait_for(engine.run_forever(), timeout=3)

    repository.delete_older_than.assert_awaited_once()
    age = datetime.now(UTC) - repository.delete_older_than.await_args.args[0]
    assert age.total_seconds() == pytest.approx(30 * 86400, abs=5)


async def test_retention_keeps_everything_unless_configured():
    repository = AsyncMock()
    engine = DetectionEngine(
        config_from_dict({}),
        AsyncMock(),
        InMemoryTrackStore(),
        [],
        NullNotifier(),
        repository=repository,
    )
    await asyncio.wait_for(engine._enforce_retention(), timeout=1)
    repository.delete_older_than.assert_not_awaited()
