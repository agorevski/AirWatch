"""Detect ISR-style racetrack flight patterns."""

from __future__ import annotations

import math

from ..models import Detection, angular_difference, clamp_confidence, normalize_heading
from ._common import ConfiguredDetector, build_detection
from .base import DetectionContext


class RacetrackDetector(ConfiguredDetector):
    """Detect repeated opposite-direction legs connected by turns."""

    name = "racetrack"
    title = "Racetrack pattern"
    emoji = "🏁"
    min_points = 8

    def evaluate(self, ctx: DetectionContext) -> list[Detection]:
        headings = [normalize_heading(p.heading) for p in ctx.track.points if p.heading is not None]
        if len(headings) < self.min_points:
            return []

        min_laps = int(self._opt(ctx, "min_laps", 2))
        tolerance = float(self._opt(ctx, "heading_tolerance_degrees", 35.0))
        sin2 = sum(math.sin(math.radians(h * 2.0)) for h in headings)
        cos2 = sum(math.cos(math.radians(h * 2.0)) for h in headings)
        axis_strength = math.hypot(sin2, cos2) / len(headings)
        axis = (math.degrees(math.atan2(sin2, cos2)) / 2.0) % 180.0
        leg_headings = (normalize_heading(axis), normalize_heading(axis + 180.0))

        labels: list[int] = []
        counts = [0, 0]
        for heading in headings:
            diff_a = angular_difference(heading, leg_headings[0])
            diff_b = angular_difference(heading, leg_headings[1])
            if min(diff_a, diff_b) > tolerance:
                continue
            label = 0 if diff_a <= diff_b else 1
            labels.append(label)
            counts[label] += 1

        if not labels or min(counts) == 0:
            return []

        compressed: list[int] = []
        for label in labels:
            if not compressed or compressed[-1] != label:
                compressed.append(label)

        reversals = max(0, len(compressed) - 1)
        laps = reversals // 2
        labelled_fraction = len(labels) / len(headings)
        balance = min(counts) / max(counts)
        turn_consistency = self._turn_consistency(headings)

        if laps < min_laps or axis_strength < 0.55 or balance < 0.25 or labelled_fraction < 0.55:
            return []

        lap_score = min(1.0, laps / max(min_laps, 1))
        confidence = clamp_confidence(
            35
            + lap_score * 25
            + axis_strength * 20
            + balance * 10
            + labelled_fraction * 5
            + turn_consistency * 5
        )
        detection = build_detection(
            ctx,
            self,
            confidence,
            f"{self.emoji} {self.title}",
            (
                f"{ctx.track.icao} completed about {laps} racetrack laps "
                f"near {ctx.geofence.name}."
            ),
            {
                "laps": laps,
                "leg_headings": [round(leg_headings[0], 1), round(leg_headings[1], 1)],
            },
        )
        return [detection] if detection else []

    @staticmethod
    def _turn_consistency(headings: list[float]) -> float:
        turn_signs = []
        for prev, cur in zip(headings, headings[1:], strict=False):
            delta = ((cur - prev + 180.0) % 360.0) - 180.0
            if abs(delta) >= 5.0:
                turn_signs.append(1 if delta > 0 else -1)
        if not turn_signs:
            return 1.0
        positives = sum(1 for sign in turn_signs if sign > 0)
        negatives = len(turn_signs) - positives
        return max(positives, negatives) / len(turn_signs)
