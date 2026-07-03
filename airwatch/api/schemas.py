"""Pydantic schemas for the AirWatch REST API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Self

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from airwatch.geo import Geofence


class HealthResponse(BaseModel):
    """API health status."""

    status: Literal["ok"]
    version: str
    time: datetime


class GeofenceIn(BaseModel):
    """Request body for creating a geofence."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    center_lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    center_lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    radius_miles: float | None = Field(default=None, gt=0.0)
    polygon: list[tuple[float, float]] | None = None

    @field_validator("polygon")
    @classmethod
    def validate_polygon(cls, polygon: list[tuple[float, float]] | None) -> list[tuple[float, float]] | None:
        """Validate polygon vertices."""
        if polygon is None:
            return None
        if len(polygon) < 3:
            raise ValueError("polygon must contain at least 3 vertices")
        for lat, lon in polygon:
            if not -90.0 <= lat <= 90.0:
                raise ValueError("polygon latitude must be between -90 and 90")
            if not -180.0 <= lon <= 180.0:
                raise ValueError("polygon longitude must be between -180 and 180")
        return polygon

    @model_validator(mode="after")
    def validate_shape(self) -> Self:
        """Require either center/radius or polygon."""
        has_polygon = bool(self.polygon)
        has_radius = self.radius_miles is not None
        has_center = self.center_lat is not None or self.center_lon is not None
        has_complete_radius = (
            self.center_lat is not None
            and self.center_lon is not None
            and self.radius_miles is not None
        )

        if has_polygon and (has_radius or has_center):
            raise ValueError("geofence must define either radius or polygon, not both")
        if not has_polygon and not has_complete_radius:
            raise ValueError("geofence must define center_lat, center_lon, and radius_miles, or polygon")
        return self

    def to_geofence(self) -> Geofence:
        """Convert this schema into the domain geofence."""
        return Geofence(
            name=self.name,
            center_lat=self.center_lat,
            center_lon=self.center_lon,
            radius_miles=self.radius_miles,
            polygon=list(self.polygon or []),
        )


class GeofenceOut(BaseModel):
    """Response body for a geofence."""

    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    name: str
    kind: str
    center_lat: float | None = None
    center_lon: float | None = None
    radius_miles: float | None = None
    polygon: list[tuple[float, float]] = Field(default_factory=list)

    @classmethod
    def from_geofence(cls, geofence: Geofence | dict[str, Any]) -> GeofenceOut:
        """Build a response from a domain geofence or repository row."""
        if isinstance(geofence, Geofence):
            return cls.model_validate(geofence.to_dict())
        return cls.model_validate(geofence)


class DetectionOut(BaseModel):
    """Response body for a detection."""

    model_config = ConfigDict(extra="ignore", from_attributes=True, populate_by_name=True)

    id: int | None = None
    detection_type: str = Field(validation_alias=AliasChoices("detection_type", "type"))
    icao: str
    confidence: int = Field(ge=0, le=100)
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
    metadata: dict[str, Any] = Field(default_factory=dict)
