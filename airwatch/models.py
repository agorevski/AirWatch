"""Core domain models shared across AirWatch.

These dataclasses form the stable interface that every other module depends on.
Keep them dependency-free (stdlib only) so they can be imported anywhere.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


def utcnow() -> datetime:
    """Timezone-aware UTC now. Use everywhere instead of datetime.utcnow()."""
    return datetime.now(UTC)


@dataclass(slots=True)
class Aircraft:
    """A single observed aircraft state vector from a provider."""

    icao: str
    callsign: str | None = None
    registration: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    altitude_ft: int | None = None
    ground_speed_kt: float | None = None
    heading: float | None = None
    vertical_rate: int | None = None
    aircraft_type: str | None = None
    source: str = "unknown"
    timestamp: datetime = field(default_factory=utcnow)
    ingested_at: datetime | None = None

    def __post_init__(self) -> None:
        # Normalize the ICAO hex identifier; it is the primary key everywhere.
        self.icao = (self.icao or "").strip().lower()
        if self.callsign:
            self.callsign = self.callsign.strip() or None

    @property
    def has_position(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "icao": self.icao,
            "callsign": self.callsign,
            "registration": self.registration,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "altitude_ft": self.altitude_ft,
            "ground_speed_kt": self.ground_speed_kt,
            "heading": self.heading,
            "vertical_rate": self.vertical_rate,
            "aircraft_type": self.aircraft_type,
            "source": self.source,
            "timestamp": self.timestamp.isoformat(),
            "ingested_at": self.ingested_at.isoformat() if self.ingested_at else None,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Aircraft:
        received = d.get("ingested_at")
        if isinstance(received, str):
            received = datetime.fromisoformat(received)
        ts = d.get("timestamp")
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts)
        elif ts is None:
            ts = utcnow()
        return cls(
            icao=d["icao"],
            callsign=d.get("callsign"),
            registration=d.get("registration"),
            latitude=d.get("latitude"),
            longitude=d.get("longitude"),
            altitude_ft=d.get("altitude_ft"),
            ground_speed_kt=d.get("ground_speed_kt"),
            heading=d.get("heading"),
            vertical_rate=d.get("vertical_rate"),
            aircraft_type=d.get("aircraft_type"),
            source=d.get("source", "unknown"),
            timestamp=ts,
            ingested_at=received,
        )


@dataclass(slots=True)
class TrackPoint:
    """A single time-stamped position in an aircraft track."""

    latitude: float
    longitude: float
    altitude_ft: int | None
    ground_speed_kt: float | None
    heading: float | None
    timestamp: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "latitude": self.latitude,
            "longitude": self.longitude,
            "altitude_ft": self.altitude_ft,
            "ground_speed_kt": self.ground_speed_kt,
            "heading": self.heading,
            "timestamp": self.timestamp.isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TrackPoint:
        ts = d["timestamp"]
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts)
        return cls(
            latitude=d["latitude"],
            longitude=d["longitude"],
            altitude_ft=d.get("altitude_ft"),
            ground_speed_kt=d.get("ground_speed_kt"),
            heading=d.get("heading"),
            timestamp=ts,
        )

    @classmethod
    def from_aircraft(cls, ac: Aircraft) -> TrackPoint:
        return cls(
            latitude=ac.latitude,  # type: ignore[arg-type]
            longitude=ac.longitude,  # type: ignore[arg-type]
            altitude_ft=ac.altitude_ft,
            ground_speed_kt=ac.ground_speed_kt,
            heading=ac.heading,
            timestamp=ac.timestamp,
        )


@dataclass(slots=True)
class Track:
    """An ordered series of positions for one aircraft over a time window."""

    icao: str
    points: list[TrackPoint] = field(default_factory=list)
    callsign: str | None = None
    registration: str | None = None

    def __post_init__(self) -> None:
        self.points.sort(key=lambda p: p.timestamp)

    def __len__(self) -> int:
        return len(self.points)

    @property
    def duration_seconds(self) -> float:
        if len(self.points) < 2:
            return 0.0
        return (self.points[-1].timestamp - self.points[0].timestamp).total_seconds()

    @property
    def duration_minutes(self) -> float:
        return self.duration_seconds / 60.0

    @property
    def first_seen(self) -> datetime | None:
        return self.points[0].timestamp if self.points else None

    @property
    def last_seen(self) -> datetime | None:
        return self.points[-1].timestamp if self.points else None

    def centroid(self) -> tuple[float, float] | None:
        if not self.points:
            return None
        lat = sum(p.latitude for p in self.points) / len(self.points)
        lon = sum(p.longitude for p in self.points) / len(self.points)
        return lat, lon

    def average_speed_kt(self) -> float | None:
        speeds = [p.ground_speed_kt for p in self.points if p.ground_speed_kt is not None]
        if not speeds:
            return None
        return sum(speeds) / len(speeds)


@dataclass(slots=True)
class Detection:
    """The result of a detector firing on an aircraft within a geofence.

    confidence is always an int 0-100.
    """

    detection_type: str
    icao: str
    confidence: int
    first_seen: datetime
    last_seen: datetime
    geofence_name: str | None = None
    callsign: str | None = None
    registration: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    altitude_ft: int | None = None
    title: str = ""
    summary: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.icao = (self.icao or "").strip().lower()
        # Clamp confidence into the canonical 0-100 range.
        self.confidence = max(0, min(100, int(round(self.confidence))))

    @property
    def duration_minutes(self) -> float:
        return (self.last_seen - self.first_seen).total_seconds() / 60.0

    def suppression_key(self) -> str:
        """Key used by alert suppression for `same_alert` throttling."""
        return f"{self.detection_type}:{self.icao}:{self.geofence_name or '*'}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "detection_type": self.detection_type,
            "icao": self.icao,
            "confidence": self.confidence,
            "first_seen": self.first_seen.isoformat(),
            "last_seen": self.last_seen.isoformat(),
            "geofence_name": self.geofence_name,
            "callsign": self.callsign,
            "registration": self.registration,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "altitude_ft": self.altitude_ft,
            "title": self.title,
            "summary": self.summary,
            "metadata": self.metadata,
        }


def clamp_confidence(value: float) -> int:
    """Helper used by detectors to produce a valid 0-100 integer confidence."""
    return max(0, min(100, int(round(value))))


def normalize_heading(deg: float) -> float:
    """Wrap a heading into [0, 360)."""
    return deg % 360.0


def angular_difference(a: float, b: float) -> float:
    """Smallest absolute difference between two bearings in degrees (0-180)."""
    d = abs((a - b) % 360.0)
    return min(d, 360.0 - d)


def is_finite_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)
