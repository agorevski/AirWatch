"""Detect slow, tight helicopter hovering."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from datetime import timedelta
from itertools import accumulate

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

        points = ctx.track.points
        lookback = self._opt(ctx, "lookback_minutes", None)
        if lookback is not None and points:
            if float(lookback) <= min_duration_minutes:
                raise ValueError("lookback_minutes must exceed min_duration_minutes")
            cutoff = points[-1].timestamp - timedelta(minutes=float(lookback))
            points = points[bisect_left(points, cutoff, key=lambda p: p.timestamp):]
        best: tuple[list[TrackPoint], float, float, float] | None = None
        for temporal_segment in split_by_observation_gap(points, gap_limit):
            for segment in self._low_speed_segments(temporal_segment, max_speed_kt):
                candidate = self._best_tight_run(
                    segment, radius_miles, best[1] if best else min_duration_minutes
                )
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
        points: Sequence[TrackPoint], radius_miles: float, min_minutes: float = -1.0
    ) -> tuple[list[TrackPoint], float, float, float] | None:
        if len(points) < 2 or (points[-1].timestamp - points[0].timestamp).total_seconds() / 60 <= min_minutes:
            return None

        lat = list(accumulate((p.latitude for p in points), initial=0.0))
        lon = list(accumulate((p.longitude for p in points), initial=0.0))
        best: tuple[list[TrackPoint], float, float, float] | None = None
        # Try longest windows first. A stationary track needs just one radius scan.
        for start, first in enumerate(points):
            if (points[-1].timestamp - first.timestamp).total_seconds() / 60 <= min_minutes:
                break
            end = len(points) - 1
            while end > start:
                duration = (points[end].timestamp - first.timestamp).total_seconds() / 60
                if duration <= min_minutes:
                    break
                count = end - start + 1
                centroid_lat = (lat[end + 1] - lat[start]) / count
                centroid_lon = (lon[end + 1] - lon[start]) / count
                last = points[end]
                if haversine_miles(centroid_lat, centroid_lon, last.latitude, last.longitude) > radius_miles:
                    end -= 1
                    continue
                observed_radius = 0.0
                for index in range(start, end + 1):
                    point = points[index]
                    distance = haversine_miles(
                        centroid_lat, centroid_lon, point.latitude, point.longitude
                    )
                    if distance > radius_miles:
                        # No circle can contain two points more than a diameter apart.
                        separation = haversine_miles(
                            first.latitude, first.longitude, point.latitude, point.longitude
                        )
                        end = index - 1 if separation > 2 * radius_miles else end - 1
                        break
                    observed_radius = max(observed_radius, distance)
                else:
                    window = points[start : end + 1]
                    speeds = [p.ground_speed_kt for p in window if p.ground_speed_kt is not None]
                    best = (list(window), duration, observed_radius, sum(speeds) / len(speeds))
                    min_minutes = duration
                    break
        return best
