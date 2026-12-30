"""Assemble a fully-wired :class:`~airwatch.engine.DetectionEngine` from config.

This is the single place that knows how to construct every concrete component
(provider, store, detectors, enrichment, repository, notifier, map renderer)
and choose sensible defaults so the system runs locally with **zero external
services**: ``provider=mock``, ``store=memory``, ``notifier=console``.
"""

from __future__ import annotations

import logging
from contextlib import AsyncExitStack
from functools import partial
from typing import cast

from .cache import build_track_store
from .cache.base import TrackStore
from .config import AirWatchConfig
from .detectors import build_detectors
from .engine import DetectionEngine
from .geo import Geofence
from .notifications import AlertSuppressor, build_notifier
from .notifications.discord_bot import BotServices
from .notifications.factory import NotifierKind
from .providers.factory import build_provider

logger = logging.getLogger("airwatch.builder")


async def build_engine(
    config: AirWatchConfig,
    *,
    notifier_kind: str | None = None,
    store_backend: str | None = None,
    use_maps: bool = True,
    use_basemap: bool = True,
) -> DetectionEngine:
    """Construct and wire a DetectionEngine.

    Construction owns each acquired resource until the completed engine is
    returned; ownership then transfers to the caller, which must call
    ``await engine.close()``. Parameters mirror CLI flags so ``run``/``simulate``
    can override config.
    """
    async with AsyncExitStack() as resources:
        provider = build_provider(config.provider)
        if hasattr(provider, "close"):
            resources.push_async_callback(provider.close)

        backend = store_backend or (
            "redis" if config.redis.url and "redis://" in config.redis.url else "memory"
        )
        store: TrackStore = build_track_store(config, backend=backend)  # type: ignore[arg-type]
        if hasattr(store, "close"):
            resources.push_async_callback(store.close)

        detectors = build_detectors(config.detectors, config.detector_options)

        enrichment = _build_enrichment(config)
        if enrichment is not None and hasattr(enrichment, "close"):
            resources.push_async_callback(enrichment.close)

        repository = await _build_repository(config)
        if repository is not None and hasattr(repository, "close"):
            resources.push_async_callback(repository.close)

        suppressor = AlertSuppressor(
            same_alert_minutes=config.suppression.same_alert_minutes,
            same_aircraft_minutes=config.suppression.same_aircraft_minutes,
        )

        map_renderer = None
        if use_maps:
            try:
                from .maps import render_track_snapshot

                map_renderer = partial(render_track_snapshot, use_basemap=use_basemap)
            except Exception:
                logger.warning("map rendering unavailable", exc_info=True)

        services = _build_bot_services(config, store, repository)
        selected_kind = cast(NotifierKind | None, notifier_kind or config.notifier)
        notifier = build_notifier(
            config, suppressor=suppressor, kind=selected_kind, services=services
        )
        if hasattr(notifier, "close"):
            resources.push_async_callback(notifier.close)

        engine = DetectionEngine(
            config,
            provider=provider,
            store=store,
            detectors=detectors,
            notifier=notifier,
            repository=repository,
            enrichment=enrichment,
            map_renderer=map_renderer,
        )
        services.create_geofence = _geofence_creator(config, repository, engine)
        # Give slash commands that list detections access to the live in-process
        # buffer when no database is configured.
        if repository is None:
            services.list_detections = _detections_from_engine(engine)
        resources.pop_all()
        return engine


def _build_bot_services(config: AirWatchConfig, store, repository) -> BotServices:
    """Wire Discord slash-command handlers over the live components."""

    async def find_aircraft(query: str):
        q = (query or "").strip().lower()
        ac = await store.get_latest(q)
        if ac is None and repository is not None and hasattr(repository, "get_detections"):
            rows = await repository.get_detections(limit=1, icao=q)
            return rows[0] if rows else None
        return ac.to_dict() if ac is not None else None

    async def list_nearby():
        icaos = await store.list_active(within_seconds=600)
        out = []
        for icao in icaos:
            ac = await store.get_latest(icao)
            if ac is None or not ac.has_position:
                continue
            for fence in config.geofences:
                if fence.contains(ac.latitude, ac.longitude):
                    out.append({"icao": icao, "callsign": ac.callsign, "geofence": fence.name})
                    break
        return out

    async def list_detections(detection_type: str | None, limit: int):
        if repository is not None and hasattr(repository, "get_detections"):
            return await repository.get_detections(limit=limit, detection_type=detection_type)
        return []

    async def add_watchlist(identifier: str):
        ident = (identifier or "").strip().lower()
        if ident and ident not in config.whitelist:
            config.whitelist.append(ident)
        return {"whitelist": list(config.whitelist)}

    return BotServices(
        track_store=store,
        repository=repository,
        geofences=config.geofences,
        watchlist=config.whitelist,
        find_aircraft=find_aircraft,
        list_nearby=list_nearby,
        list_detections=list_detections,
        add_watchlist=add_watchlist,
    )


def _geofence_creator(config: AirWatchConfig, repository, engine: DetectionEngine):
    async def create_geofence(name: str, lat: float, lon: float, radius_miles: float):
        fence = Geofence(name=name, center_lat=lat, center_lon=lon, radius_miles=radius_miles)
        config.geofences.append(fence)
        engine.add_geofence(fence)
        if repository is not None and hasattr(repository, "add_geofence"):
            try:
                await repository.add_geofence(fence)
            except Exception:
                logger.warning("failed to persist geofence", exc_info=True)
        return fence.to_dict()

    return create_geofence


def _detections_from_engine(engine: DetectionEngine):
    async def list_detections(detection_type: str | None, limit: int):
        items = engine.recent_detections
        if detection_type:
            items = [d for d in items if d.detection_type == detection_type]
        return [d.to_dict() for d in items[-limit:]]

    return list_detections


def _build_enrichment(config: AirWatchConfig):
    try:
        from .enrichment import EnrichmentService

        return EnrichmentService.from_config(config)
    except Exception:
        logger.debug("enrichment unavailable", exc_info=True)
        return None


async def _build_repository(config: AirWatchConfig):
    if not config.database.enabled or not config.database.dsn:
        return None
    try:
        from .db.repository import Repository

        async with AsyncExitStack() as resources:
            repo = await Repository.create(config.database.dsn)
            resources.push_async_callback(repo.close)
            await repo.init_schema()
            resources.pop_all()
            return repo
    except Exception:
        logger.warning("database unavailable; running without persistence", exc_info=True)
        return None
