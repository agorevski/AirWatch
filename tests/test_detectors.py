from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from airwatch.detectors import (
    DETECTORS_BY_NAME,
    CircularOrbitDetector,
    HoverDetector,
    LongDwellDetector,
    LowAltitudeLoiterDetector,
    NightActivityDetector,
    RacetrackDetector,
    RepeatedPassesDetector,
    UnknownAircraftDetector,
    build_detectors,
)
from airwatch.detectors.base import DetectionContext
from airwatch.geo import Geofence
from tests.conftest import assert_detection_fired, make_track, point_at


def run_detector(detector, track, geofence, **options):
    return detector.run(DetectionContext(track=track, geofence=geofence, options=options))


def test_registry_contains_all_eight_detectors():
    expected = {
        "repeated_passes",
        "circular_orbit",
        "racetrack",
        "hover",
        "low_altitude",
        "long_dwell",
        "night_activity",
        "unknown_aircraft",
    }
    assert set(DETECTORS_BY_NAME) == expected
    detectors = build_detectors({name: True for name in expected}, {})
    assert {det.name for det in detectors} == expected


def test_circular_orbit_detector_fires_for_compact_sweep(radius_geofence, center, base_time):
    points = [
        point_at(center, bearing=b, distance_miles=0.8, timestamp=base_time + timedelta(minutes=i), heading=b + 90)
        for i, b in enumerate(range(0, 361, 30))
    ]
    track = make_track(points)
    det = assert_detection_fired(
        run_detector(CircularOrbitDetector(), track, radius_geofence), "circular_orbit"
    )
    assert det.metadata["coverage_degrees"] >= 300
    assert det.metadata["radius_miles"] < 1.0


def test_circular_orbit_detector_ignores_straight_transit(radius_geofence, center, base_time):
    points = [
        point_at(center, bearing=90, distance_miles=-2 + i * 0.4, timestamp=base_time + timedelta(minutes=i), heading=90)
        for i in range(12)
    ]
    assert run_detector(CircularOrbitDetector(), make_track(points), radius_geofence) == []


def test_hover_detector_fires_for_slow_tight_duration(radius_geofence, center, base_time):
    points = [
        point_at(center, bearing=i * 60, distance_miles=0.08, timestamp=base_time + timedelta(minutes=i * 5), speed_kt=12, heading=i * 60)
        for i in range(6)
    ]
    det = assert_detection_fired(run_detector(HoverDetector(), make_track(points), radius_geofence), "hover")
    assert det.metadata["duration_minutes"] == pytest.approx(25)
    assert det.metadata["max_radius_miles"] < 0.5


def test_hover_detector_ignores_fast_or_short_tracks(radius_geofence, center, base_time):
    fast = [
        point_at(center, bearing=i, distance_miles=0.05, timestamp=base_time + timedelta(minutes=i * 5), speed_kt=40)
        for i in range(6)
    ]
    short = [
        point_at(center, bearing=i, distance_miles=0.05, timestamp=base_time + timedelta(minutes=i * 2), speed_kt=10)
        for i in range(6)
    ]
    assert run_detector(HoverDetector(), make_track(fast), radius_geofence) == []
    assert run_detector(HoverDetector(), make_track(short), radius_geofence) == []


def test_repeated_passes_detector_fires_for_three_entries(center, base_time):
    fence = Geofence("Target", center_lat=center[0], center_lon=center[1], radius_miles=1.0)
    points = []
    for i in range(3):
        points.append(point_at(center, bearing=90, distance_miles=2.0, timestamp=base_time + timedelta(minutes=i * 10), heading=270))
        points.append(point_at(center, bearing=90, distance_miles=0.2, timestamp=base_time + timedelta(minutes=i * 10 + 1), heading=270))
        points.append(point_at(center, bearing=270, distance_miles=2.0, timestamp=base_time + timedelta(minutes=i * 10 + 2), heading=270))
    det = assert_detection_fired(
        run_detector(RepeatedPassesDetector(), make_track(points), fence), "repeated_passes"
    )
    assert det.metadata["passes"] == 3


def test_repeated_passes_detector_ignores_single_entry(center, base_time):
    fence = Geofence("Target", center_lat=center[0], center_lon=center[1], radius_miles=1.0)
    points = [
        point_at(center, bearing=90, distance_miles=2, timestamp=base_time),
        point_at(center, bearing=90, distance_miles=0.2, timestamp=base_time + timedelta(minutes=1)),
        point_at(center, bearing=90, distance_miles=0.1, timestamp=base_time + timedelta(minutes=2)),
    ]
    assert run_detector(RepeatedPassesDetector(), make_track(points), fence) == []


def test_racetrack_detector_fires_for_opposite_legs(radius_geofence, center, base_time):
    headings = [90, 90, 90, 270, 270, 270, 90, 90, 90, 270, 270, 270, 90, 90]
    points = [
        point_at(center, bearing=90 if h == 90 else 270, distance_miles=0.5 + (i % 3) * 0.1, timestamp=base_time + timedelta(minutes=i), heading=h)
        for i, h in enumerate(headings)
    ]
    det = assert_detection_fired(run_detector(RacetrackDetector(), make_track(points), radius_geofence), "racetrack")
    assert det.metadata["laps"] >= 2
    assert len(det.metadata["leg_headings"]) == 2


def test_racetrack_detector_ignores_one_way_transit(radius_geofence, center, base_time):
    points = [
        point_at(center, bearing=90, distance_miles=i * 0.1, timestamp=base_time + timedelta(minutes=i), heading=90)
        for i in range(10)
    ]
    assert run_detector(RacetrackDetector(), make_track(points), radius_geofence) == []


def test_low_altitude_detector_fires_for_low_slow_loiter(radius_geofence, center, base_time):
    points = [
        point_at(center, bearing=i * 45, distance_miles=0.5, timestamp=base_time + timedelta(minutes=i * 5), altitude_ft=1000, speed_kt=80)
        for i in range(5)
    ]
    det = assert_detection_fired(
        run_detector(LowAltitudeLoiterDetector(), make_track(points), radius_geofence), "low_altitude"
    )
    assert det.metadata["duration_minutes"] == pytest.approx(20)
    assert det.metadata["min_altitude_ft"] == 1000


def test_low_altitude_detector_ignores_high_or_fast_tracks(radius_geofence, center, base_time):
    high = [
        point_at(center, bearing=i, distance_miles=0.5, timestamp=base_time + timedelta(minutes=i * 5), altitude_ft=3000, speed_kt=80)
        for i in range(5)
    ]
    fast = [
        point_at(center, bearing=i, distance_miles=0.5, timestamp=base_time + timedelta(minutes=i * 5), altitude_ft=1000, speed_kt=150)
        for i in range(5)
    ]
    assert run_detector(LowAltitudeLoiterDetector(), make_track(high), radius_geofence) == []
    assert run_detector(LowAltitudeLoiterDetector(), make_track(fast), radius_geofence) == []


def test_long_dwell_detector_fires_for_threshold_inside(center, base_time):
    fence = Geofence("Small", center_lat=center[0], center_lon=center[1], radius_miles=1.0)
    points = [
        point_at(center, bearing=i * 30, distance_miles=0.4, timestamp=base_time + timedelta(minutes=i * 8))
        for i in range(5)
    ]
    det = assert_detection_fired(run_detector(LongDwellDetector(), make_track(points), fence), "long_dwell")
    assert det.metadata["dwell_minutes"] == pytest.approx(32)
    assert det.metadata["tier"] == 30


def test_long_dwell_detector_ignores_short_dwell(center, base_time):
    fence = Geofence("Small", center_lat=center[0], center_lon=center[1], radius_miles=1.0)
    points = [
        point_at(center, bearing=i, distance_miles=0.4, timestamp=base_time + timedelta(minutes=i * 5))
        for i in range(3)
    ]
    assert run_detector(LongDwellDetector(), make_track(points), fence) == []


def test_night_activity_detector_fires_for_night_points(radius_geofence, center):
    start = datetime(2026, 1, 1, 23, 0, tzinfo=UTC)
    points = [
        point_at(center, timestamp=start + timedelta(minutes=i * 10), distance_miles=0.5)
        for i in range(3)
    ]
    det = assert_detection_fired(
        run_detector(NightActivityDetector(), make_track(points), radius_geofence), "night_activity"
    )
    assert det.metadata["night_fraction"] == 1.0


def test_night_activity_detector_ignores_daytime(radius_geofence, center):
    start = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    points = [
        point_at(center, timestamp=start + timedelta(minutes=i * 10), distance_miles=0.5)
        for i in range(3)
    ]
    assert run_detector(NightActivityDetector(), make_track(points), radius_geofence) == []


def test_unknown_aircraft_detector_fires_for_missing_reg_and_callsign(radius_geofence, center, base_time):
    points = [point_at(center, timestamp=base_time, distance_miles=0.5)]
    track = make_track(points, callsign=None, registration=None)
    det = assert_detection_fired(run_detector(UnknownAircraftDetector(), track, radius_geofence), "unknown_aircraft")
    assert det.metadata["missing_fields"] == ["registration", "callsign"]


def test_unknown_aircraft_detector_ignores_identified_aircraft(radius_geofence, center, base_time):
    points = [point_at(center, timestamp=base_time, distance_miles=0.5)]
    assert run_detector(UnknownAircraftDetector(), make_track(points), radius_geofence) == []
