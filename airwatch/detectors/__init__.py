"""Detection engine detectors."""

from __future__ import annotations

from .base import DetectionContext, Detector
from .circular_orbit import CircularOrbitDetector
from .hover import HoverDetector
from .long_dwell import LongDwellDetector
from .low_altitude import LowAltitudeLoiterDetector
from .night_activity import NightActivityDetector
from .racetrack import RacetrackDetector
from .registry import ALL_DETECTORS, DETECTORS_BY_NAME, build_detectors
from .repeated_passes import RepeatedPassesDetector
from .unknown_aircraft import UnknownAircraftDetector

__all__ = [
    "ALL_DETECTORS",
    "DETECTORS_BY_NAME",
    "CircularOrbitDetector",
    "DetectionContext",
    "Detector",
    "HoverDetector",
    "LongDwellDetector",
    "LowAltitudeLoiterDetector",
    "NightActivityDetector",
    "RacetrackDetector",
    "RepeatedPassesDetector",
    "UnknownAircraftDetector",
    "build_detectors",
]
