from __future__ import annotations

from airwatch.cache.memory_store import InMemoryTrackStore
from airwatch.config import config_from_dict
from airwatch.detectors import build_detectors
from airwatch.engine import DetectionEngine
from airwatch.geo import Geofence
from airwatch.notifications.base import NullNotifier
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
