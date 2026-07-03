from __future__ import annotations

from datetime import timedelta

from airwatch.notifications.suppression import AlertSuppressor
from tests.conftest import make_detection


def test_alert_suppressor_duplicate_same_aircraft_window_after_window_and_prune(base_time):
    now = base_time

    def clock():
        return now

    suppressor = AlertSuppressor(same_alert_minutes=60, same_aircraft_minutes=30, clock=clock)
    first = make_detection("hover", "abc123", "Home", first_seen=base_time)
    duplicate = make_detection("hover", "abc123", "Home", first_seen=base_time)
    other_type = make_detection("night_activity", "abc123", "Home", first_seen=base_time)

    assert suppressor.should_send(first) is True
    suppressor.record(first)
    assert suppressor.should_send(duplicate) is False
    assert suppressor.should_send(other_type) is False

    now = base_time + timedelta(minutes=61)
    assert suppressor.should_send(duplicate) is True
    suppressor.prune()
    assert suppressor._by_key == {}
    assert suppressor._by_icao == {}
