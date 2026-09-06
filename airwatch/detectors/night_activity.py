"""Detect aircraft activity during configured night hours."""

from __future__ import annotations

from datetime import UTC

from ..models import Detection, TrackPoint, clamp_confidence
from ._common import ConfiguredDetector, build_detection, points_inside_geofence
from .base import DetectionContext


class NightActivityDetector(ConfiguredDetector):
    """Detect aircraft active inside a geofence during night hours."""

    name = "night_activity"
    title = "Night activity"
    emoji = "🌙"
    min_points = 1

    def evaluate(self, ctx: DetectionContext) -> list[Detection]:
        inside_points = points_inside_geofence(ctx)
        if not inside_points:
            return []

        night_points = [p for p in inside_points if self._is_night_hour(p, ctx)]
        if not night_points:
            return []

        night_fraction = len(night_points) / len(inside_points)
        dwell_minutes = self._duration_minutes(inside_points)
        dwell_score = min(1.0, dwell_minutes / 60.0)
        confidence = clamp_confidence(30 + night_fraction * 45 + dwell_score * 25)
        detection = build_detection(
            ctx,
            self,
            confidence,
            f"{self.emoji} {self.title}",
            (
                f"{ctx.track.icao} was active in {ctx.geofence.name} during night hours "
                f"({night_fraction:.0%} of in-geofence points)."
            ),
            {
                "night_fraction": round(night_fraction, 3),
                "dwell_minutes": round(dwell_minutes, 1),
            },
            points=night_points,
        )
        return [detection] if detection else []

    @staticmethod
    def _is_night_hour(point: TrackPoint, ctx: DetectionContext) -> bool:
        timestamp = point.timestamp
        # Naive timestamps remain supported and are interpreted as UTC.
        utc_timestamp = (
            timestamp.replace(tzinfo=UTC)
            if timestamp.tzinfo is None
            else timestamp.astimezone(UTC)
        )
        hour = utc_timestamp.hour
        start = ctx.night_start_hour % 24
        end = ctx.night_end_hour % 24
        if start == end:
            return True
        if start < end:
            return start <= hour < end
        return hour >= start or hour < end

    @staticmethod
    def _duration_minutes(points: list[TrackPoint]) -> float:
        if len(points) < 2:
            return 0.0
        return (points[-1].timestamp - points[0].timestamp).total_seconds() / 60.0
