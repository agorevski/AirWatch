"""In-memory alert throttling for notification sinks."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, cast

from ..models import Detection, utcnow


class AlertSuppressor:
    """Time-based throttle for duplicate and same-aircraft alerts."""

    def __init__(
        self,
        same_alert_minutes: int | object = 60,
        same_aircraft_minutes: int = 30,
        *,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        if not isinstance(same_alert_minutes, int) and hasattr(
            same_alert_minutes, "same_alert_minutes"
        ):
            config = same_alert_minutes
            same_alert_minutes = int(getattr(config, "same_alert_minutes", 60))
            same_aircraft_minutes = int(getattr(config, "same_aircraft_minutes", 30))
        self.same_alert_minutes = max(0, int(cast(Any, same_alert_minutes)))
        self.same_aircraft_minutes = max(0, int(same_aircraft_minutes))
        self.clock = clock
        self._by_key: dict[str, datetime] = {}
        self._by_icao: dict[str, datetime] = {}

    def should_send(self, detection: Detection) -> bool:
        """Return False when the detection is inside either throttle window."""
        self.prune()
        return not self.is_suppressed(detection)

    def is_suppressed(self, detection: Detection) -> bool:
        """Check the throttle windows without modifying any state."""
        now = self.clock()

        last_key = self._by_key.get(detection.suppression_key())
        if last_key and self._within(now, last_key, self.same_alert_minutes):
            return True

        last_aircraft = self._by_icao.get(detection.icao)
        if last_aircraft and self._within(now, last_aircraft, self.same_aircraft_minutes):
            return True

        return False

    def record(self, detection: Detection) -> None:
        """Record that a detection was actually emitted."""
        now = self.clock()
        self._by_key[detection.suppression_key()] = now
        self._by_icao[detection.icao] = now
        self.prune(now)

    def prune(self, now: datetime | None = None) -> None:
        """Drop expired throttle entries."""
        now = now or self.clock()
        self._prune_map(self._by_key, now, self.same_alert_minutes)
        self._prune_map(self._by_icao, now, self.same_aircraft_minutes)

    @staticmethod
    def _within(now: datetime, then: datetime, minutes: int) -> bool:
        if minutes <= 0:
            return False
        return now - then < timedelta(minutes=minutes)

    @classmethod
    def _prune_map(cls, values: dict[str, datetime], now: datetime, minutes: int) -> None:
        if minutes <= 0:
            values.clear()
            return
        expired = [key for key, seen_at in values.items() if not cls._within(now, seen_at, minutes)]
        for key in expired:
            values.pop(key, None)
