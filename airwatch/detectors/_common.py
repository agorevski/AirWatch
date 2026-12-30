"""Shared helpers for detector implementations."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import Any

from ..models import Detection, TrackPoint, clamp_confidence, is_finite_number
from .base import DetectionContext, Detector

_MISSING = object()


class ConfiguredDetector(Detector):
    """Detector base with optional registry-provided configuration."""

    def __init__(self, options: dict[str, Any] | None = None) -> None:
        self.options = options or {}

    def _opt(self, ctx: DetectionContext, key: str, default: Any) -> Any:
        direct = ctx.options.get(key, _MISSING)
        if direct is not _MISSING:
            return direct

        nested = ctx.options.get(self.name)
        if isinstance(nested, dict) and key in nested:
            return nested[key]

        return self.options.get(key, default)


def build_detection(
    ctx: DetectionContext,
    detector: Detector,
    confidence: float,
    title: str,
    summary: str,
    metadata: dict[str, Any],
    points: Sequence[TrackPoint] | None = None,
) -> Detection | None:
    """Create a standard Detection populated from the relevant track points."""

    source = list(points) if points is not None else ctx.track.points
    if not source:
        return None

    adjusted_confidence = confidence
    result_metadata = dict(metadata)
    if ctx.is_whitelisted:
        adjusted_confidence *= 0.55
        result_metadata["whitelisted"] = True

    first = source[0]
    last = source[-1]
    return Detection(
        detection_type=detector.name,
        icao=ctx.track.icao,
        confidence=clamp_confidence(adjusted_confidence),
        first_seen=first.timestamp,
        last_seen=last.timestamp,
        geofence_name=ctx.geofence.name,
        callsign=ctx.track.callsign,
        registration=ctx.track.registration,
        latitude=last.latitude,
        longitude=last.longitude,
        altitude_ft=last.altitude_ft,
        title=title,
        summary=summary,
        metadata=result_metadata,
    )


def points_inside_geofence(ctx: DetectionContext) -> list[TrackPoint]:
    """Return track points located inside the context geofence."""

    return [p for p in ctx.track.points if ctx.geofence.contains(p.latitude, p.longitude)]


def duration_minutes(points: Sequence[TrackPoint]) -> float:
    """Return minutes between the first and last of the ordered points."""
    if len(points) < 2:
        return 0.0
    return (points[-1].timestamp - points[0].timestamp).total_seconds() / 60.0


def longest_run(
    segments: Iterable[Sequence[TrackPoint]],
    qualifies: Callable[[TrackPoint], bool],
) -> list[TrackPoint]:
    """Return the longest-lasting contiguous qualifying run within any one segment.

    The earliest run wins ties; runs without elapsed time yield an empty list.
    """
    best: list[TrackPoint] = []
    for segment in segments:
        current: list[TrackPoint] = []
        for point in segment:
            if qualifies(point):
                current.append(point)
                continue
            if duration_minutes(current) > duration_minutes(best):
                best = current
            current = []
        if duration_minutes(current) > duration_minutes(best):
            best = current
    return best


def split_by_observation_gap(
    points: Sequence[TrackPoint],
    max_observation_gap_seconds: Any,
) -> list[list[TrackPoint]]:
    """Split ordered points where adjacent observations exceed the gap limit."""
    if max_observation_gap_seconds is not None and (
        isinstance(max_observation_gap_seconds, bool)
        or not is_finite_number(max_observation_gap_seconds)
        or max_observation_gap_seconds <= 0
    ):
        raise ValueError("max_observation_gap_seconds must be None or a finite positive number")

    if not points:
        return []

    segments: list[list[TrackPoint]] = [[points[0]]]
    previous = points[0]
    for point in points[1:]:
        gap_seconds = (point.timestamp - previous.timestamp).total_seconds()
        if gap_seconds < 0:
            raise ValueError("track point timestamps must be in nondecreasing order")
        if max_observation_gap_seconds is not None and gap_seconds > max_observation_gap_seconds:
            segments.append([])
        segments[-1].append(point)
        previous = point
    return segments
