"""Detector registry and factory helpers."""

from __future__ import annotations

from .base import Detector
from .circular_orbit import CircularOrbitDetector
from .hover import HoverDetector
from .long_dwell import LongDwellDetector
from .low_altitude import LowAltitudeLoiterDetector
from .night_activity import NightActivityDetector
from .racetrack import RacetrackDetector
from .repeated_passes import RepeatedPassesDetector
from .unknown_aircraft import UnknownAircraftDetector

ALL_DETECTORS: list[type[Detector]] = [
    RepeatedPassesDetector,
    CircularOrbitDetector,
    RacetrackDetector,
    HoverDetector,
    LowAltitudeLoiterDetector,
    LongDwellDetector,
    NightActivityDetector,
    UnknownAircraftDetector,
]

DETECTORS_BY_NAME: dict[str, type[Detector]] = {cls.name: cls for cls in ALL_DETECTORS}


def build_detectors(enabled: dict[str, bool], options: dict[str, dict]) -> list[Detector]:
    """Construct enabled detector instances with their configured options."""

    detectors: list[Detector] = []
    for detector_cls in ALL_DETECTORS:
        if not enabled.get(detector_cls.name, False):
            continue
        detector_options = options.get(detector_cls.name, {})
        detectors.append(detector_cls(detector_options))  # type: ignore[call-arg]
    return detectors
