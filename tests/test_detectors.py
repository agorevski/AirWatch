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
from airwatch.detectors._common import longest_run, split_by_observation_gap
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


def test_hover_bounds_dense_track_without_truncating_history(radius_geofence, base_time):
    points = [
        point_at(timestamp=base_time + timedelta(seconds=i * 5), speed_kt=0)
        for i in range(17280)
    ]
    track = make_track(points)
    det = assert_detection_fired(
        run_detector(HoverDetector(), track, radius_geofence, lookback_minutes=25), "hover"
    )
    assert det.duration_minutes == 25
    assert len(track.points) == 17280


def test_hover_finds_longest_interior_run(radius_geofence, base_time):
    points = [
        point_at(timestamp=base_time + timedelta(minutes=i * 6), speed_kt=10, distance_miles=d)
        for i, d in enumerate([2, 0, 0.1, 0, 0.1, 0, 2])
    ]
    det = assert_detection_fired(run_detector(HoverDetector(), make_track(points), radius_geofence), "hover")
    assert det.duration_minutes == 24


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


@pytest.mark.parametrize(
    "detector",
    [LongDwellDetector(), HoverDetector(), LowAltitudeLoiterDetector()],
)
def test_duration_detectors_do_not_span_observation_gaps(
    detector, radius_geofence, center, base_time
):
    points = [
        point_at(
            center,
            timestamp=base_time + timedelta(minutes=minute),
            distance_miles=0.1,
            altitude_ft=1000,
            speed_kt=10,
        )
        for minute in (0, 1, 40, 41)
    ]
    assert (
        run_detector(
            detector,
            make_track(points),
            radius_geofence,
            max_observation_gap_seconds=120,
        )
        == []
    )


@pytest.mark.parametrize(
    "detector",
    [LongDwellDetector(), HoverDetector(), LowAltitudeLoiterDetector()],
)
def test_duration_detector_gap_option_validation(
    detector, radius_geofence, center, base_time
):
    track = make_track(
        [
            point_at(center, timestamp=base_time, altitude_ft=1000, speed_kt=10),
            point_at(
                center,
                timestamp=base_time + timedelta(minutes=1),
                altitude_ft=1000,
                speed_kt=10,
            ),
            point_at(
                center,
                timestamp=base_time + timedelta(minutes=2),
                altitude_ft=1000,
                speed_kt=10,
            ),
        ]
    )
    for invalid in (0, -1, True, "60", float("nan"), float("inf")):
        with pytest.raises(ValueError, match="max_observation_gap_seconds"):
            run_detector(
                detector,
                track,
                radius_geofence,
                max_observation_gap_seconds=invalid,
            )


def test_gap_splitter_keeps_equality_and_rejects_decreasing_timestamps(
    center, base_time
):
    points = [
        point_at(center, timestamp=base_time),
        point_at(center, timestamp=base_time + timedelta(seconds=120)),
        point_at(center, timestamp=base_time + timedelta(seconds=241)),
    ]
    assert [len(segment) for segment in split_by_observation_gap(points, 120)] == [2, 1]
    assert split_by_observation_gap(points, None) == [points]
    with pytest.raises(ValueError, match="nondecreasing"):
        split_by_observation_gap([points[1], points[0]], 120)


@pytest.mark.parametrize(
    ("detector", "options", "duration_key"),
    [
        (LongDwellDetector(), {"thresholds_minutes": [15]}, "dwell_minutes"),
        (HoverDetector(), {"min_duration_minutes": 15}, "duration_minutes"),
        (LowAltitudeLoiterDetector(), {"min_duration_minutes": 15}, "duration_minutes"),
    ],
)
def test_duration_detectors_select_dense_winning_segment(
    detector, options, duration_key, radius_geofence, center, base_time
):
    minutes = (0, 1, 40, 50, 60)
    points = [
        point_at(
            center,
            timestamp=base_time + timedelta(minutes=minute),
            distance_miles=0.1,
            altitude_ft=1000,
            speed_kt=10,
        )
        for minute in minutes
    ]
    detections = run_detector(
        detector,
        make_track(points),
        radius_geofence,
        max_observation_gap_seconds=600,
        **options,
    )
    det = assert_detection_fired(detections, detector.name)
    assert det.first_seen == base_time + timedelta(minutes=40)
    assert det.last_seen == base_time + timedelta(minutes=60)
    assert det.metadata[duration_key] == pytest.approx(20)


def test_gap_splitting_does_not_reconnect_disqualifying_points(
    radius_geofence, center, base_time
):
    times = [base_time + timedelta(minutes=i * 10) for i in range(4)]
    outside = point_at(center, timestamp=times[1], distance_miles=10)
    missing_speed = point_at(center, timestamp=times[1], speed_kt=None)
    missing_altitude = point_at(center, timestamp=times[1], altitude_ft=None, speed_kt=10)
    ordinary = [
        point_at(center, timestamp=value, distance_miles=0.1, altitude_ft=1000, speed_kt=10)
        for value in times
    ]
    for detector, replacement in (
        (LongDwellDetector(), outside),
        (HoverDetector(), missing_speed),
        (LowAltitudeLoiterDetector(), missing_altitude),
    ):
        points = list(ordinary)
        points[1] = replacement
        assert (
            run_detector(
                detector,
                make_track(points),
                radius_geofence,
                max_observation_gap_seconds=3600,
            )
            == []
        )


def test_night_activity_uses_utc_for_offset_and_naive_timestamps(
    radius_geofence, center
):
    utc_night = datetime.fromisoformat("2026-01-01T23:30:00+00:00")
    offset_night = datetime.fromisoformat("2026-01-01T18:30:00-05:00")
    naive_night = datetime(2026, 1, 1, 23, 30)
    original = offset_night
    detections = [
        assert_detection_fired(
            run_detector(
                NightActivityDetector(),
                make_track([point_at(center, timestamp=timestamp)]),
                radius_geofence,
            ),
            "night_activity",
        )
        for timestamp in (utc_night, offset_night, naive_night)
    ]
    assert {det.confidence for det in detections} == {75}
    assert {det.metadata["night_fraction"] for det in detections} == {1.0}
    assert detections[0].first_seen == detections[1].first_seen
    assert offset_night is original
    assert offset_night.utcoffset() == timedelta(hours=-5)

    utc_day = datetime.fromisoformat("2026-01-01T22:30:00+00:00")
    offset_day = datetime.fromisoformat("2026-01-02T00:30:00+02:00")
    for timestamp in (utc_day, offset_day):
        assert (
            run_detector(
                NightActivityDetector(),
                make_track([point_at(center, timestamp=timestamp)]),
                radius_geofence,
            )
            == []
        )


def test_night_activity_preserves_window_boundaries_and_nonwrapping_semantics(
    radius_geofence, center
):
    for timestamp, expected in (
        (datetime.fromisoformat("2026-01-02T01:00:00+02:00"), True),  # 23:00 UTC
        (datetime.fromisoformat("2026-01-02T07:00:00+02:00"), False),  # 05:00 UTC
    ):
        result = run_detector(
            NightActivityDetector(),
            make_track([point_at(center, timestamp=timestamp)]),
            radius_geofence,
        )
        assert bool(result) is expected

    point = point_at(center, timestamp=datetime(2026, 1, 1, 12, tzinfo=UTC))
    ctx = DetectionContext(
        track=make_track([point]),
        geofence=radius_geofence,
        night_start_hour=9,
        night_end_hour=17,
    )
    assert NightActivityDetector._is_night_hour(point, ctx)
    ctx.night_start_hour = ctx.night_end_hour = 12
    assert NightActivityDetector._is_night_hour(point, ctx)


def test_longest_run_stays_within_segments_and_keeps_earliest_tie(center, base_time):
    def run(*minutes, altitude_ft=1000):
        return [
            point_at(
                center,
                bearing=0,
                distance_miles=0,
                timestamp=base_time + timedelta(minutes=minute),
                altitude_ft=altitude_ft,
            )
            for minute in minutes
        ]

    first, tie, trailing = run(0, 5), run(7, 12), run(13, 17)
    segments = [[*first, *run(6, altitude_ft=9000), *tie], trailing]

    def is_low(point):
        return point.altitude_ft < 2000

    assert longest_run(segments, is_low) == first
    assert longest_run([run(0)], is_low) == []
