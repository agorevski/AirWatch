"""Detector plugin interface and shared detection context.

Every detector consumes a :class:`DetectionContext` (one aircraft's track plus
the geofence it is being evaluated against, plus config) and returns zero or
more :class:`~airwatch.models.Detection` objects, each carrying a 0-100
confidence score.

Detectors must be **pure** with respect to their inputs (no I/O, no global
state) so they are trivially unit-testable with synthetic tracks.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any

from ..geo import Geofence
from ..models import Detection, Track


@dataclass(slots=True)
class DetectionContext:
    """Inputs handed to a detector for a single (aircraft, geofence) pair."""

    track: Track
    geofence: Geofence
    options: dict[str, Any] = field(default_factory=dict)
    night_start_hour: int = 23
    night_end_hour: int = 5
    #: aircraft that are explicitly whitelisted (benign) -> lower/suppressed
    is_whitelisted: bool = False

    @property
    def icao(self) -> str:
        return self.track.icao


class Detector(abc.ABC):
    """Abstract base class for all detectors."""

    #: stable machine name, also the config key under `detectors:`
    name: str = "base"
    #: human friendly label used in alert titles
    title: str = "Detection"
    #: emoji prefix for Discord titles
    emoji: str = "✈️"
    #: minimum number of track points required to even attempt evaluation
    min_points: int = 2

    def applicable(self, ctx: DetectionContext) -> bool:
        """Cheap pre-filter; default requires enough points."""
        return len(ctx.track) >= self.min_points

    @abc.abstractmethod
    def evaluate(self, ctx: DetectionContext) -> list[Detection]:
        """Return detections (possibly empty) for this context."""
        raise NotImplementedError

    def run(self, ctx: DetectionContext) -> list[Detection]:
        """Guarded entry point used by the engine."""
        if not self.applicable(ctx):
            return []
        return self.evaluate(ctx)

    def _opt(self, ctx: DetectionContext, key: str, default: Any) -> Any:
        return ctx.options.get(key, default)
