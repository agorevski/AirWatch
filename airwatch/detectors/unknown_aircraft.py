"""Detect aircraft with missing public identifiers."""

from __future__ import annotations

from ..models import Detection, clamp_confidence
from ._common import ConfiguredDetector, build_detection, points_inside_geofence
from .base import DetectionContext


class UnknownAircraftDetector(ConfiguredDetector):
    """Detect in-geofence aircraft missing registration or callsign."""

    name = "unknown_aircraft"
    title = "Unknown aircraft"
    emoji = "❔"
    min_points = 1

    def evaluate(self, ctx: DetectionContext) -> list[Detection]:
        inside_points = points_inside_geofence(ctx)
        if not inside_points:
            return []

        missing_fields = []
        if not self._present(ctx.track.registration):
            missing_fields.append("registration")
        if not self._present(ctx.track.callsign):
            missing_fields.append("callsign")
        if not missing_fields:
            return []

        confidence = 65 if len(missing_fields) == 2 else 45
        confidence = clamp_confidence(confidence + min(10, len(inside_points)))
        detection = build_detection(
            ctx,
            self,
            confidence,
            f"{self.emoji} {self.title}",
            (
                f"{ctx.track.icao} is active in {ctx.geofence.name} with missing "
                f"{', '.join(missing_fields)}."
            ),
            {
                "missing_fields": missing_fields,
            },
            points=inside_points,
        )
        return [detection] if detection else []

    @staticmethod
    def _present(value: str | None) -> bool:
        return bool(value and value.strip())
