"""Detect slow, tight helicopter hovering."""

from __future__ import annotations

from collections.abc import Sequence

from ..geo import haversine_miles
from ..models import Detection, TrackPoint, clamp_confidence
from ._common import ConfiguredDetector, build_detection, split_by_observation_gap
from .base import DetectionContext


class HoverDetector(ConfiguredDetector):
    """Detect sustained low-speed hovering within a tight radius."""

    name = "hover"
    title = "Hovering aircraft"
    emoji = "🚁"
    min_points = 3

    def evaluate(self, ctx: DetectionContext) -> list[Detection]:
        max_speed_kt = float(self._opt(ctx, "max_speed_kt", 25.0))
        radius_miles = float(self._opt(ctx, "radius_miles", 0.5))
        min_duration_minutes = float(self._opt(ctx, "min_duration_minutes", 20.0))
        gap_limit = self._opt(ctx, "max_observation_gap_seconds", None)

        best: tuple[list[TrackPoint], float, float, float] | None = None
        for temporal_segment in split_by_observation_gap(ctx.track.points, gap_limit):
            for segment in self._low_speed_segments(temporal_segment, max_speed_kt):
                candidate = self._best_tight_run(segment, radius_miles)
                if candidate is None:
                    continue
                run, duration, observed_radius, avg_speed = candidate
                if best is None or duration > best[1]:
                    best = (run, duration, observed_radius, avg_speed)

        if best is None:
            return []

        run, duration, observed_radius, avg_speed = best
        if duration <= min_duration_minutes:
            return []

        duration_score = min(1.0, duration / max(min_duration_minutes * 2.0, 1e-6))
        tightness_score = max(0.0, 1.0 - observed_radius / max(radius_miles, 1e-6))
        speed_score = max(0.0, 1.0 - avg_speed / max(max_speed_kt, 1e-6))
        confidence = clamp_confidence(
            40 + duration_score * 35 + tightness_score * 15 + speed_score * 10
        )
        detection = build_detection(
            ctx,
            self,
            confidence,
            f"{self.emoji} {self.title}",
            (
                f"{ctx.track.icao} hovered near {ctx.geofence.name} for "
                f"{duration:.1f} minutes."
            ),
            {
                "duration_minutes": round(duration, 1),
                "max_radius_miles": round(observed_radius, 3),
                "avg_speed": round(avg_speed, 1),
            },
            points=run,
        )
        return [detection] if detection else []

    @staticmethod
    def _low_speed_segments(points: Sequence[TrackPoint], max_speed_kt: float) -> list[list[TrackPoint]]:
        segments: list[list[TrackPoint]] = []
        current: list[TrackPoint] = []
        for point in points:
            if point.ground_speed_kt is not None and point.ground_speed_kt < max_speed_kt:
                current.append(point)
                continue
            if current:
                segments.append(current)
                current = []
        if current:
            segments.append(current)
        return segments

    @staticmethod
    def _best_tight_run(
        points: Sequence[TrackPoint], radius_miles: float
    ) -> tuple[list[TrackPoint], float, float, float] | None:
        if len(points) < 2:
            return None

        best: tuple[list[TrackPoint], float, float, float] | None = None
        for start in range(len(points) - 1):
            for end in range(start + 1, len(points)):
                window = list(points[start : end + 1])
                centroid_lat = sum(p.latitude for p in window) / len(window)
                centroid_lon = sum(p.longitude for p in window) / len(window)
                radii = [
                    haversine_miles(centroid_lat, centroid_lon, p.latitude, p.longitude)
                    for p in window
                ]
                observed_radius = max(radii)
                if observed_radius > radius_miles:
                    continue
                duration = (window[-1].timestamp - window[0].timestamp).total_seconds() / 60.0
                speeds = [p.ground_speed_kt for p in window if p.ground_speed_kt is not None]
                avg_speed = sum(speeds) / len(speeds)
                if best is None or duration > best[1]:
                    best = (window, duration, observed_radius, avg_speed)
        return best
