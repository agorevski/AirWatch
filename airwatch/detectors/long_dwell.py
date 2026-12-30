"""Detect long continuous dwell inside a geofence."""

from __future__ import annotations

from ..models import Detection, clamp_confidence
from ._common import (
    ConfiguredDetector,
    build_detection,
    duration_minutes,
    longest_run,
    split_by_observation_gap,
)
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
        best = longest_run(
            split_by_observation_gap(ctx.track.points, gap_limit),
            lambda point: ctx.geofence.contains(point.latitude, point.longitude),
        )
        dwell_minutes = duration_minutes(best)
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
