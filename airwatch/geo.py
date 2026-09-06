"""Geospatial utilities and geofence implementations.

Pure-Python (no heavy deps) so it is trivially unit-testable and importable
everywhere. Distances use the haversine formula on a spherical Earth, which is
accurate to well within the tolerances AirWatch needs.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from .models import is_finite_number

EARTH_RADIUS_MILES = 3958.7613
EARTH_RADIUS_KM = 6371.0088
MILES_PER_KM = 0.621371
FEET_PER_MILE = 5280.0


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two lat/lon points in statute miles."""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return EARTH_RADIUS_MILES * c


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    return haversine_miles(lat1, lon1, lat2, lon2) / MILES_PER_KM


def bearing_degrees(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial bearing (forward azimuth) from point 1 to point 2 in degrees [0,360)."""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dlambda = math.radians(lon2 - lon1)
    x = math.sin(dlambda) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlambda)
    theta = math.atan2(x, y)
    return (math.degrees(theta) + 360.0) % 360.0


def destination_point(
    lat: float, lon: float, bearing_deg: float, distance_miles: float
) -> tuple[float, float]:
    """Compute the destination point given a start, bearing and distance."""
    ang = distance_miles / EARTH_RADIUS_MILES
    brng = math.radians(bearing_deg)
    p1 = math.radians(lat)
    l1 = math.radians(lon)
    p2 = math.asin(
        math.sin(p1) * math.cos(ang) + math.cos(p1) * math.sin(ang) * math.cos(brng)
    )
    l2 = l1 + math.atan2(
        math.sin(brng) * math.sin(ang) * math.cos(p1),
        math.cos(ang) - math.sin(p1) * math.sin(p2),
    )
    return math.degrees(p2), (math.degrees(l2) + 540.0) % 360.0 - 180.0


def point_in_polygon(lat: float, lon: float, polygon: Sequence[tuple[float, float]]) -> bool:
    """Ray-casting point-in-polygon test. Polygon is a list of (lat, lon) vertices."""
    n = len(polygon)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        yi, xi = polygon[i]  # (lat, lon)
        yj, xj = polygon[j]
        intersects = ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-15) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


@dataclass(slots=True)
class Geofence:
    """A named monitored region with a complete circle or valid polygon.

    Circle coordinates and polygon vertices must be finite and in latitude/
    longitude range. A radius must be finite and non-negative. Polygon-only
    geometry may omit its center or provide a complete, valid center pair.
    """

    name: str
    center_lat: float | None = None
    center_lon: float | None = None
    radius_miles: float | None = None
    polygon: list[tuple[float, float]] = field(default_factory=list)
    id: int | None = None

    def __post_init__(self) -> None:
        for field_name, value, minimum, maximum in (
            ("center_lat", self.center_lat, -90.0, 90.0),
            ("center_lon", self.center_lon, -180.0, 180.0),
        ):
            if value is None:
                continue
            if isinstance(value, bool) or not is_finite_number(value):
                raise ValueError(f"{field_name} must be a finite number")
            if not minimum <= value <= maximum:
                raise ValueError(f"{field_name} must be between {minimum:g} and {maximum:g}")

        complete_center = self.center_lat is not None and self.center_lon is not None
        if (self.center_lat is None) != (self.center_lon is None):
            missing = "center_lat" if self.center_lat is None else "center_lon"
            if self.radius_miles is not None:
                raise ValueError(f"{missing} is required when radius_miles is supplied")
            raise ValueError(f"{missing} is required when a polygon center is supplied")

        if self.radius_miles is not None:
            if not complete_center:
                missing = "center_lat" if self.center_lat is None else "center_lon"
                raise ValueError(f"{missing} is required when radius_miles is supplied")
            if isinstance(self.radius_miles, bool) or not is_finite_number(self.radius_miles):
                raise ValueError("radius_miles must be a finite number")
            if self.radius_miles < 0:
                raise ValueError("radius_miles must be greater than or equal to zero")

        if self.polygon:
            if len(self.polygon) < 3:
                raise ValueError("polygon must contain at least 3 vertices")
            for index, vertex in enumerate(self.polygon):
                if (
                    not isinstance(vertex, (list, tuple))
                    or len(vertex) != 2
                ):
                    raise ValueError(f"polygon vertex {index} must contain exactly 2 coordinates")
                lat, lon = vertex
                if isinstance(lat, bool) or not is_finite_number(lat):
                    raise ValueError(f"polygon vertex {index} latitude must be a finite number")
                if isinstance(lon, bool) or not is_finite_number(lon):
                    raise ValueError(f"polygon vertex {index} longitude must be a finite number")
                if not -90 <= lat <= 90:
                    raise ValueError(f"polygon vertex {index} latitude must be between -90 and 90")
                if not -180 <= lon <= 180:
                    raise ValueError(f"polygon vertex {index} longitude must be between -180 and 180")

        is_radius = (
            self.center_lat is not None
            and self.center_lon is not None
            and self.radius_miles is not None
        )
        is_polygon = len(self.polygon) >= 3
        if not is_radius and not is_polygon:
            raise ValueError(
                f"Geofence '{self.name}' must define either a radius "
                "(center + radius_miles) or a polygon of >= 3 vertices"
            )

    @property
    def kind(self) -> str:
        complete_circle = (
            self.center_lat is not None
            and self.center_lon is not None
            and self.radius_miles is not None
        )
        return "radius" if complete_circle else "polygon"

    def contains(self, lat: float, lon: float) -> bool:
        if self.kind == "radius":
            assert self.center_lat is not None
            assert self.center_lon is not None
            assert self.radius_miles is not None
            return haversine_miles(self.center_lat, self.center_lon, lat, lon) <= self.radius_miles
        return point_in_polygon(lat, lon, self.polygon)

    def distance_from_center_miles(self, lat: float, lon: float) -> float | None:
        if self.center_lat is None or self.center_lon is None:
            c = self.centroid()
            if c is None:
                return None
            clat, clon = c
        else:
            clat, clon = self.center_lat, self.center_lon
        return haversine_miles(clat, clon, lat, lon)

    def centroid(self) -> tuple[float, float] | None:
        if self.center_lat is not None and self.center_lon is not None:
            return self.center_lat, self.center_lon
        if self.polygon:
            lat = sum(p[0] for p in self.polygon) / len(self.polygon)
            lon = sum(p[1] for p in self.polygon) / len(self.polygon)
            return lat, lon
        return None

    def bounding_box(self) -> tuple[float, float, float, float] | None:
        """Return (min_lat, min_lon, max_lat, max_lon) for map rendering."""
        if self.kind == "radius":
            assert self.center_lat is not None and self.center_lon is not None
            assert self.radius_miles is not None
            # Latitude degrees per mile ~ 1/69; longitude scaled by cos(lat).
            dlat = self.radius_miles / 69.0
            dlon = self.radius_miles / (69.0 * max(math.cos(math.radians(self.center_lat)), 1e-6))
            return (
                self.center_lat - dlat,
                self.center_lon - dlon,
                self.center_lat + dlat,
                self.center_lon + dlon,
            )
        lats = [p[0] for p in self.polygon]
        lons = [p[1] for p in self.polygon]
        return (min(lats), min(lons), max(lats), max(lons))

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "center_lat": self.center_lat,
            "center_lon": self.center_lon,
            "radius_miles": self.radius_miles,
            "polygon": [list(p) for p in self.polygon],
        }

    @classmethod
    def from_dict(cls, d: dict) -> Geofence:
        polygon = [tuple(p) for p in d.get("polygon") or []]
        return cls(
            name=d["name"],
            center_lat=d.get("center_lat") if d.get("center_lat") is not None else (d.get("center") or {}).get("lat"),
            center_lon=d.get("center_lon") if d.get("center_lon") is not None else (d.get("center") or {}).get("lon"),
            radius_miles=d.get("radius_miles"),
            polygon=polygon,
            id=d.get("id"),
        )
