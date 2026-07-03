"""Detect compact circular orbit patterns."""

from __future__ import annotations

import math

import numpy as np

from ..models import Detection, clamp_confidence
from ._common import ConfiguredDetector, build_detection
from .base import DetectionContext


class CircularOrbitDetector(ConfiguredDetector):
    """Detect aircraft orbiting within a small radius."""

    name = "circular_orbit"
    title = "Circular orbit"
    emoji = "🌀"
    min_points = 8

    def evaluate(self, ctx: DetectionContext) -> list[Detection]:
        max_radius_miles = float(self._opt(ctx, "max_radius_miles", 3.0))
        min_coverage_degrees = float(self._opt(ctx, "min_coverage_degrees", 270.0))
        max_residual_miles = float(self._opt(ctx, "max_residual_miles", 0.3))

        points = ctx.track.points
        if len(points) < self.min_points:
            return []

        lat0 = sum(p.latitude for p in points) / len(points)
        lon0 = sum(p.longitude for p in points) / len(points)
        lon_scale = 69.0 * max(math.cos(math.radians(lat0)), 1e-6)
        x = np.array([(p.longitude - lon0) * lon_scale for p in points], dtype=float)
        y = np.array([(p.latitude - lat0) * 69.0 for p in points], dtype=float)

        try:
            a = np.column_stack((x, y, np.ones(len(points))))
            b = -(x * x + y * y)
            coef, *_ = np.linalg.lstsq(a, b, rcond=None)
        except np.linalg.LinAlgError:
            return []

        circle_a, circle_b, circle_c = (float(v) for v in coef)
        cx = -circle_a / 2.0
        cy = -circle_b / 2.0
        radius_sq = cx * cx + cy * cy - circle_c
        if radius_sq <= 0:
            return []

        radius = math.sqrt(radius_sq)
        distances = np.sqrt((x - cx) ** 2 + (y - cy) ** 2)
        residual = float(np.sqrt(np.mean((distances - radius) ** 2)))
        angles = [
            math.degrees(math.atan2(py - cy, px - cx)) % 360.0
            for px, py in zip(x, y, strict=False)
        ]
        coverage = 0.0
        for prev, cur in zip(angles, angles[1:], strict=False):
            delta = ((cur - prev + 180.0) % 360.0) - 180.0
            coverage += abs(delta)

        if (
            radius > max_radius_miles
            or coverage < min_coverage_degrees
            or residual > max_residual_miles
        ):
            return []

        coverage_score = min(1.0, coverage / 360.0)
        residual_score = max(0.0, 1.0 - residual / max(max_residual_miles, 1e-6))
        confidence = clamp_confidence(50 + coverage_score * 30 + residual_score * 20)
        detection = build_detection(
            ctx,
            self,
            confidence,
            f"{self.emoji} {self.title}",
            (
                f"{ctx.track.icao} flew a compact orbit near {ctx.geofence.name} "
                f"with {coverage:.0f}° of circular coverage."
            ),
            {
                "radius_miles": round(radius, 2),
                "coverage_degrees": round(coverage, 1),
                "residual": round(residual, 3),
            },
        )
        return [detection] if detection else []
