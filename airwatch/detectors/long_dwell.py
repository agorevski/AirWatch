"""Detect long continuous dwell inside a geofence."""

from __future__ import annotations

from ..models import Detection, TrackPoint, clamp_confidence
from ._common import ConfiguredDetector, build_detection, split_by_observation_gap
from .base import DetectionContext


class LongDwellDetector(ConfiguredDetector):
    """Detect aircraft continuously dwelling inside a monitored area."""

    name = "long_dwell"
    title = "Long geofence dwell"
    emoji = "⏱️"
    min_points = 2

    def evaluate(self, ctx: DetectionContext) -> list[Detection]:
        thresholds = sorted(float(v) for v in self._opt(ctx, "thresholds_minutes", [30, 60, 120]))
        if not thresholds:
            return []

        gap_limit = self._opt(ctx, "max_observation_gap_seconds", None)
        best: list[TrackPoint] = []
        for segment in split_by_observation_gap(ctx.track.points, gap_limit):
            candidate = self._longest_inside_run(segment, ctx)
            if self._duration_minutes(candidate) > self._duration_minutes(best):
                best = candidate
        dwell_minutes = self._duration_minutes(best)
        exceeded = [threshold for threshold in thresholds if dwell_minutes >= threshold]
        if not exceeded:
            return []

        tier = exceeded[-1]
        tier_index = thresholds.index(tier) + 1
        overage_score = min(15.0, ((dwell_minutes - tier) / max(tier, 1.0)) * 15.0)
        confidence = clamp_confidence(50 + tier_index * 12 + overage_score)
        detection = build_detection(
            ctx,
            self,
            confidence,
            f"{self.emoji} {self.title}",
            (
                f"{ctx.track.icao} dwelled inside {ctx.geofence.name} for "
                f"{dwell_minutes:.1f} minutes."
            ),
            {
                "dwell_minutes": round(dwell_minutes, 1),
                "tier": int(tier) if tier.is_integer() else tier,
            },
            points=best,
        )
        return [detection] if detection else []

    @staticmethod
    def _duration_minutes(points: list[TrackPoint]) -> float:
        if len(points) < 2:
            return 0.0
        return (points[-1].timestamp - points[0].timestamp).total_seconds() / 60.0

    @staticmethod
    def _longest_inside_run(
        points: list[TrackPoint], ctx: DetectionContext
    ) -> list[TrackPoint]:
        best: list[TrackPoint] = []
        current: list[TrackPoint] = []
        for point in points:
            if ctx.geofence.contains(point.latitude, point.longitude):
                current.append(point)
                continue
            if LongDwellDetector._duration_minutes(current) > LongDwellDetector._duration_minutes(best):
                best = current
            current = []
        if LongDwellDetector._duration_minutes(current) > LongDwellDetector._duration_minutes(best):
            best = current
        return best
