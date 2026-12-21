from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from airwatch.cache.memory_store import InMemoryTrackStore
from airwatch.config import config_from_dict
from airwatch.detectors import build_detectors
from airwatch.detectors.base import Detector
from airwatch.engine import DetectionEngine
from airwatch.models import Track
from airwatch.notifications.base import NullNotifier
from airwatch.providers.base import ProviderPayloadError
from airwatch.providers.mock import MockProvider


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
