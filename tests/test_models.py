from __future__ import annotations

from datetime import timedelta

from airwatch.models import Aircraft, Detection, Track, TrackPoint


def test_aircraft_normalizes_icao_and_callsign(base_time):
    aircraft = Aircraft(icao=" ABC123 ", callsign=" TEST1 ", timestamp=base_time)
    assert aircraft.icao == "abc123"
    assert aircraft.callsign == "TEST1"


def test_aircraft_to_dict_from_dict_round_trip(aircraft_factory):
    aircraft = aircraft_factory(icao="ABCDEF", callsign=" FLT42 ")
    cloned = Aircraft.from_dict(aircraft.to_dict())
    assert cloned == aircraft
    assert cloned.icao == "abcdef"


def test_track_orders_points_and_calculates_duration(base_time):
    late = TrackPoint(1, 1, 1000, 100, 90, base_time + timedelta(minutes=10))
    early = TrackPoint(0, 0, 1000, 100, 90, base_time)
    track = Track("ABC123", [late, early])
    assert track.points == [early, late]
    assert track.first_seen == base_time
    assert track.last_seen == base_time + timedelta(minutes=10)
    assert track.duration_seconds == 600
    assert track.duration_minutes == 10


def test_detection_confidence_clamping_and_suppression_key(base_time):
    high = Detection("hover", "ABC123", 150, base_time, base_time + timedelta(minutes=1), "Home")
    low = Detection("hover", "ABC123", -10, base_time, base_time + timedelta(minutes=1), None)
    assert high.confidence == 100
    assert low.confidence == 0
    assert high.icao == "abc123"
    assert high.suppression_key() == "hover:abc123:Home"
    assert low.suppression_key() == "hover:abc123:*"


def test_detection_to_dict_contains_iso_timestamps(base_time):
    det = Detection("unknown", "A0", 42, base_time, base_time + timedelta(minutes=2), metadata={"x": 1})
    data = det.to_dict()
    assert data["first_seen"] == base_time.isoformat()
    assert data["metadata"] == {"x": 1}
