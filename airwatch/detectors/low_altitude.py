"""Detect extended low-altitude loitering."""

from __future__ import annotations

from ..models import Detection, TrackPoint, clamp_confidence
from ._common import (
    ConfiguredDetector,
    build_detection,
    duration_minutes,
    longest_run,
    split_by_observation_gap,
)
from .base import DetectionContext


class LowAltitudeLoiterDetector(ConfiguredDetector):
    """Detect slow aircraft remaining below a configured altitude."""

    name = "low_altitude"
    title = "Low-altitude loiter"
    emoji = "⬇️"
    min_points = 2

    def evaluate(self, ctx: DetectionContext) -> list[Detection]:
        max_altitude_ft = float(self._opt(ctx, "max_altitude_ft", 2500.0))
        max_speed_kt = float(self._opt(ctx, "max_speed_kt", 120.0))
        min_duration_minutes = float(self._opt(ctx, "min_duration_minutes", 15.0))
        gap_limit = self._opt(ctx, "max_observation_gap_seconds", None)

        def is_low_and_slow(point: TrackPoint) -> bool:
            return (
                point.altitude_ft is not None
                and point.ground_speed_kt is not None
                and point.altitude_ft < max_altitude_ft
                and point.ground_speed_kt < max_speed_kt
            )

        best = longest_run(split_by_observation_gap(ctx.track.points, gap_limit), is_low_and_slow)
        duration = duration_minutes(best)
        if len(best) < 2 or duration <= min_duration_minutes:
            return []

        altitudes = [p.altitude_ft for p in best if p.altitude_ft is not None]
        min_altitude = min(altitudes)
        avg_altitude = sum(altitudes) / len(altitudes)
        duration_score = min(1.0, duration / max(min_duration_minutes * 2.0, 1e-6))
        altitude_score = max(0.0, 1.0 - avg_altitude / max(max_altitude_ft, 1e-6))
        confidence = clamp_confidence(45 + duration_score * 35 + altitude_score * 20)
        detection = build_detection(
            ctx,
            self,
            confidence,
            f"{self.emoji} {self.title}",
            (
                f"{ctx.track.icao} remained low and slow near {ctx.geofence.name} "
                f"for {duration:.1f} minutes."
            ),
            {
                "duration_minutes": round(duration, 1),
                "min_altitude_ft": min_altitude,
                "avg_altitude_ft": round(avg_altitude, 1),
            },
            points=best,
        )
        return [detection] if detection else []
