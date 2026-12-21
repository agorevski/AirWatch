"""Bounded, single-aircraft history for the map's replay panel."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, timedelta
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import FastAPI, HTTPException, Path, Query
from pydantic import AwareDatetime

from airwatch.models import TrackPoint, is_finite_number, utcnow

if TYPE_CHECKING:
    from airwatch.engine import DetectionEngine

logger = logging.getLogger(__name__)
_MAX_POINTS = 3600
_MAX_EVENTS = 200


def _valid_position(lat: Any, lon: Any) -> bool:
    return (
        is_finite_number(lat) and -90 <= lat <= 90 and is_finite_number(lon) and -180 <= lon <= 180
    )


def _point(point: TrackPoint) -> dict[str, Any]:
    data = point.to_dict()
    for field in ("heading", "altitude_ft", "ground_speed_kt"):
        if not is_finite_number(data[field]):
            data[field] = None
    return data


def register_tracks(app: FastAPI, engine: DetectionEngine) -> None:
    @app.get("/api/tracks/{icao}")
    async def track_history(
        icao: Annotated[str, Path(pattern=r"^~?[a-zA-Z0-9_-]{1,16}$")],
        minutes: Annotated[int, Query(ge=1, le=1440)] = 60,
        end: AwareDatetime | None = None,
    ) -> dict[str, Any]:
        """Return observations and detection markers in an inclusive UTC interval."""
        icao = icao.lower()
        try:
            until = end.astimezone(UTC) if end else utcnow()
            start = until - timedelta(minutes=minutes)
        except OverflowError as exc:
            raise HTTPException(422, "Invalid time range") from exc

        points: list[TrackPoint] = []
        events: list[Any] = []
        partial = False
        history = getattr(engine, "history", None)
        try:
            cached = await engine.store.get_track(
                icao, window_seconds=None if end else minutes * 60 + 1
            )
            # Compressed mock runs can advance the observation clock beyond wall time.
            if not end and cached.last_seen and cached.last_seen > until:
                until = cached.last_seen
                start = until - timedelta(minutes=minutes)
        except Exception:
            logger.warning("Track cache unavailable", exc_info=True)
            cached = None
            partial = True
        available = cached is not None
        if engine.repository is not None:
            try:
                points, events = await engine.repository.replay(icao, start, until, _MAX_EVENTS)
                available = True
            except Exception:
                logger.warning("Track archive unavailable", exc_info=True)
                partial = True
        if history is not None:
            try:
                local, markers_local = await asyncio.to_thread(
                    history.replay, icao, start, until, _MAX_EVENTS
                )
                points.extend(local)
                events.extend(markers_local)
                available = True
            except Exception:
                logger.warning("Local history unavailable", exc_info=True)
                partial = True
        if not available:
            raise HTTPException(503, "Track history unavailable")
        if cached is not None:
            points.extend(cached.points)

        by_time = {
            p.timestamp: p
            for p in points
            if start <= p.timestamp <= until and _valid_position(p.latitude, p.longitude)
        }
        times = sorted(by_time)
        if len(times) > _MAX_POINTS:
            # Uniform sampling preserves both ends, even for a full day at 1 Hz.
            stride = (len(times) - 1) / (_MAX_POINTS - 1)
            times = [times[round(i * stride)] for i in range(_MAX_POINTS)]

        events.extend(
            {
                "detection_type": det.detection_type,
                "last_seen": det.last_seen,
                "latitude": det.latitude,
                "longitude": det.longitude,
                "confidence": det.confidence,
            }
            for det in engine.recent_detections
            if det.icao == icao and start <= det.last_seen <= until
        )
        markers = {}
        for event in events:
            lat, lon = event["latitude"], event["longitude"]
            if not _valid_position(lat, lon):
                lat = lon = None
            key = (event["last_seen"], event["detection_type"])
            markers[key] = {
                "last_seen": key[0],
                "type": key[1],
                "lat": lat,
                "lon": lon,
                "confidence": event["confidence"],
            }
        return {
            "icao": icao,
            "start": start,
            "end": until,
            "points": [_point(by_time[t]) for t in times],
            "detections": [markers[k] for k in sorted(markers)[-_MAX_EVENTS:]],
            "partial": partial,
        }
