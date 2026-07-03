from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from airwatch.geo import Geofence, destination_point
from airwatch.models import Aircraft, Detection, Track, TrackPoint

CENTER = (47.61, -122.33)
BASE_TIME = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def center() -> tuple[float, float]:
    return CENTER


@pytest.fixture
def base_time() -> datetime:
    return BASE_TIME


@pytest.fixture
def radius_geofence(center: tuple[float, float]) -> Geofence:
    return Geofence("Home", center_lat=center[0], center_lon=center[1], radius_miles=5.0)


def point_at(
    center: tuple[float, float] = CENTER,
    *,
    bearing: float = 0.0,
    distance_miles: float = 0.0,
    timestamp: datetime = BASE_TIME,
    altitude_ft: int | None = 5000,
    speed_kt: float | None = 100.0,
    heading: float | None = None,
) -> TrackPoint:
    lat, lon = destination_point(center[0], center[1], bearing, distance_miles)
    return TrackPoint(lat, lon, altitude_ft, speed_kt, heading if heading is not None else bearing, timestamp)


def make_track(
    points: list[TrackPoint],
    *,
    icao: str = "ABC123",
    callsign: str | None = "TEST1",
    registration: str | None = "N123AW",
) -> Track:
    return Track(icao=icao, points=points, callsign=callsign, registration=registration)


def make_detection(
    detection_type: str = "hover",
    icao: str = "abc123",
    geofence_name: str | None = "Home",
    *,
    first_seen: datetime = BASE_TIME,
    last_seen: datetime | None = None,
    metadata: dict | None = None,
) -> Detection:
    return Detection(
        detection_type=detection_type,
        icao=icao,
        confidence=80,
        first_seen=first_seen,
        last_seen=last_seen or first_seen + timedelta(minutes=30),
        geofence_name=geofence_name,
        callsign="TEST1",
        registration="N123AW",
        latitude=CENTER[0],
        longitude=CENTER[1],
        altitude_ft=1200,
        title="Test detection",
        summary="Synthetic detection",
        metadata=metadata or {},
    )


def assert_detection_fired(detections: list[Detection], expected_type: str) -> Detection:
    assert len(detections) == 1
    det = detections[0]
    assert det.detection_type == expected_type
    assert 1 <= det.confidence <= 100
    assert det.metadata
    return det


@pytest.fixture
def aircraft_factory(base_time: datetime):
    def _factory(**overrides):
        values = {
            "icao": "ABC123",
            "callsign": "TEST1",
            "registration": "N123AW",
            "latitude": CENTER[0],
            "longitude": CENTER[1],
            "altitude_ft": 1000,
            "ground_speed_kt": 100.0,
            "heading": 90.0,
            "vertical_rate": 0,
            "aircraft_type": "C172",
            "source": "test",
            "timestamp": base_time,
        }
        values.update(overrides)
        return Aircraft(**values)

    return _factory
