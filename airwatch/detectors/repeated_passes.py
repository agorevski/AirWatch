"""Detect repeated entries into a monitored geofence."""

from __future__ import annotations

from ..models import Detection, clamp_confidence
from ._common import ConfiguredDetector, build_detection
from .base import DetectionContext


class RepeatedPassesDetector(ConfiguredDetector):
    """Detect aircraft repeatedly crossing into a geofence."""

    name = "repeated_passes"
    title = "Repeated geofence passes"
    emoji = "🔁"
    min_points = 2

    def evaluate(self, ctx: DetectionContext) -> list[Detection]:
        min_crossings = int(self._opt(ctx, "min_crossings", 3))
        inside = [ctx.geofence.contains(p.latitude, p.longitude) for p in ctx.track.points]
        crossings = sum(1 for prev, cur in zip(inside, inside[1:], strict=False) if not prev and cur)

        if crossings < min_crossings:
            return []

        duration_minutes = ctx.track.duration_minutes
        confidence = clamp_confidence(55 + (crossings - min_crossings) * 15 + crossings * 5)
        detection = build_detection(
            ctx,
            self,
            confidence,
            f"{self.emoji} {self.title}",
            (
                f"{ctx.track.icao} entered {ctx.geofence.name} {crossings} times "
                f"over {duration_minutes:.1f} minutes."
            ),
            {
                "passes": crossings,
                "duration_minutes": round(duration_minutes, 1),
            },
        )
        return [detection] if detection else []
