"""A minimal interactive live-map web app for AirWatch.

Serves a single Leaflet page plus a JSON state endpoint that reflects the live
in-process track store and recent detections. No database required.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from airwatch import __version__
from airwatch.config import AirWatchConfig
from airwatch.models import utcnow

if TYPE_CHECKING:
    from airwatch.engine import DetectionEngine

_INDEX_HTML = (Path(__file__).parent / "index.html").read_text(encoding="utf-8")


def _geofence_to_dict(fence: Any) -> dict[str, Any]:
    centroid = fence.centroid()
    return {
        "name": fence.name,
        "kind": fence.kind,
        "center": ({"lat": centroid[0], "lon": centroid[1]} if centroid else None),
        "radius_miles": fence.radius_miles,
        "polygon": [[p[0], p[1]] for p in fence.polygon],
    }


async def _collect_state(engine: DetectionEngine, config: AirWatchConfig) -> dict[str, Any]:
    store = engine.store
    fences = engine.geofences

    aircraft: list[dict[str, Any]] = []
    for icao in await store.list_active(within_seconds=300):
        ac = await store.get_latest(icao)
        if ac is None or not ac.has_position:
            continue
        assert ac.latitude is not None
        assert ac.longitude is not None
        inside = [f.name for f in fences if f.contains(ac.latitude, ac.longitude)]
        aircraft.append(
            {
                "icao": ac.icao,
                "callsign": ac.callsign,
                "registration": ac.registration,
                "lat": ac.latitude,
                "lon": ac.longitude,
                "altitude_ft": ac.altitude_ft,
                "ground_speed_kt": ac.ground_speed_kt,
                "heading": ac.heading,
                "aircraft_type": ac.aircraft_type,
                "geofences": inside,
            }
        )

    detections: list[dict[str, Any]] = []
    for det in engine.recent_detections[-50:]:
        detections.append(
            {
                "type": det.detection_type,
                "icao": det.icao,
                "callsign": det.callsign,
                "geofence": det.geofence_name,
                "confidence": det.confidence,
                "lat": det.latitude,
                "lon": det.longitude,
                "title": det.title,
                "summary": det.summary,
                "last_seen": det.last_seen.isoformat(),
            }
        )
    detections.reverse()  # newest first

    return {
        "now": utcnow().isoformat(),
        "refresh_seconds": config.map.refresh_seconds,
        "geofences": [_geofence_to_dict(f) for f in fences],
        "aircraft": aircraft,
        "detections": detections,
    }


def create_map_app(engine: DetectionEngine, config: AirWatchConfig) -> FastAPI:
    """Create the FastAPI app serving the interactive map and its state endpoint."""
    app = FastAPI(title="AirWatch Map", version=__version__)
    app.state.engine = engine
    app.state.config = config

    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        return _INDEX_HTML

    @app.get("/api/state")
    async def state() -> dict[str, Any]:
        return await _collect_state(engine, config)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    return app
