"""AirWatch dashboard, live snapshots and browser assets."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse

from airwatch import __version__
from airwatch.config import AirWatchConfig
from airwatch.models import utcnow
from airwatch.web.insights import register_insights
from airwatch.web.tracks import register_tracks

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
    active = await store.list_active(within_seconds=300)
    for ac in await store.get_latest_many(active):
        if ac is None or not ac.has_position:
            continue
        assert ac.latitude is not None
        assert ac.longitude is not None
        inside = [f.name for f in fences if f.contains(ac.latitude, ac.longitude)]
        aircraft.append(
            {
                "icao": ac.icao,
                "timestamp": ac.timestamp.isoformat(),
                "ingested_at": ac.ingested_at.isoformat() if ac.ingested_at else None,
                "source": ac.source,
                "vertical_rate": ac.vertical_rate,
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

    now = utcnow()
    if engine.poll_failed:
        status = "error"
    elif engine.last_poll is None:
        status = "waiting"
    elif (now - engine.last_poll).total_seconds() > max(
        15, 2 * config.provider.poll_interval_seconds
    ):
        status = "stale"
    else:
        status = "live"
    return {
        "now": now.isoformat(),
        "mode": "simulation" if config.provider.type == "mock" else "live",
        "feed_status": status,
        "poll_seconds": config.provider.poll_interval_seconds,
        "adsb_fi": urlsplit(str(config.provider.options.get("base_url", ""))).hostname
        == "opendata.adsb.fi",
        "active_source": getattr(engine.provider, "active_source", None) or config.provider.type,
        "poll_latency_ms": engine.poll_latency_ms,
        "availability_pct": (
            round(100 * sum(engine.poll_results) / len(engine.poll_results), 1)
            if engine.poll_results
            else None
        ),
        "history_enabled": engine.history is not None,
        "last_poll": engine.last_poll.isoformat() if engine.last_poll else None,
        "refresh_seconds": config.map.refresh_seconds,
        "geofences": [_geofence_to_dict(f) for f in fences],
        "aircraft": aircraft,
        "detections": detections,
    }


def create_map_app(engine: DetectionEngine, config: AirWatchConfig) -> FastAPI:
    """Create the FastAPI app serving the interactive map and its state endpoint."""
    from .sky import register_sky
    from .stream import register_stream
    from .weather import register_weather

    app = FastAPI(title="AirWatch Map", version=__version__)
    # Starlette 0.46+ passes text/event-stream through; older versions would buffer /api/stream.
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)
    app.state.engine = engine
    app.state.config = config
    register_tracks(app, engine)
    register_insights(app, engine)
    register_sky(app, engine)
    register_weather(app, engine)
    register_stream(app, engine, config, _collect_state)

    @app.get("/manifest.webmanifest")
    async def manifest() -> FileResponse:
        return FileResponse(
            Path(__file__).with_name("manifest.webmanifest"), media_type="application/manifest+json"
        )

    @app.get("/sw.js")
    async def service_worker() -> FileResponse:
        return FileResponse(
            Path(__file__).with_name("sw.js"), headers={"Cache-Control": "no-cache"}
        )

    @app.get("/assets/{name}")
    async def asset(name: str) -> FileResponse:
        if name not in {
            "dashboard.css",
            "dashboard.js",
            "insights.js",
            "insights.css",
            "replay.js",
            "replay.css",
            "feed.js",
            "trajectory.js",
            "weather.js",
            "weather.css",
            "sky.js",
            "sky.css",
            "radar.js",
            "radar.css",
            "mobile.js",
            "icon.svg",
            "icon-192.png",
            "icon-512.png",
        }:
            raise HTTPException(404)
        return FileResponse(Path(__file__).with_name(name))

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
