"""AirWatch detection engine.

Ties together the provider (data source), the Redis/in-memory track store,
the detectors, optional enrichment, the database, and the notifier into a
single asyncio loop:

    poll provider -> enrich -> cache positions -> persist tracks ->
    reconstruct tracks -> run detectors over geofences -> persist + notify

The engine is deliberately split into small ``async`` steps and a
``process_once`` method so it can be unit-tested without any timers, network,
Discord, Redis or Postgres (use the in-memory store + console/null notifier).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

from .cache.base import TrackStore
from .config import AirWatchConfig
from .detectors.base import DetectionContext, Detector
from .geo import Geofence
from .models import Aircraft, Detection, Track, utcnow
from .notifications.base import Notifier

logger = logging.getLogger("airwatch.engine")


class DetectionEngine:
    """Orchestrates ingestion, detection and notification."""

    def __init__(
        self,
        config: AirWatchConfig,
        provider: Any,
        store: TrackStore,
        detectors: list[Detector],
        notifier: Notifier,
        *,
        repository: Any | None = None,
        enrichment: Any | None = None,
        map_renderer: Any | None = None,
        geofences: list[Geofence] | None = None,
    ) -> None:
        self.config = config
        self.provider = provider
        self.store = store
        self.detectors = detectors
        self.notifier = notifier
        self.repository = repository
        self.enrichment = enrichment
        self.map_renderer = map_renderer
        self.geofences = list(geofences if geofences is not None else config.geofences)
        self._stop = asyncio.Event()
        #: rolling record of detections used for the daily digest
        self.recent_detections: list[Detection] = []
        #: every icao we have ever observed (for "new aircraft" digest metric)
        self._seen_icaos: set[str] = set()
        self._new_icaos_today: set[str] = set()

    # ----------------------------------------------------------------- ingest
    async def ingest(self) -> list[Aircraft]:
        """Fetch a snapshot from the provider and store positions."""
        aircraft = await self.provider.get_aircraft()
        positioned = [a for a in aircraft if a.has_position]
        if self.enrichment is not None:
            for ac in positioned:
                try:
                    await self.enrichment.enrich(ac)
                except Exception:  # enrichment must never break ingestion
                    logger.debug("enrichment failed for %s", ac.icao, exc_info=True)
        await self.store.add_many(positioned)
        for ac in positioned:
            if ac.icao not in self._seen_icaos:
                self._seen_icaos.add(ac.icao)
                self._new_icaos_today.add(ac.icao)
        if self.repository is not None and positioned:
            try:
                await self.repository.insert_tracks(positioned)
            except Exception:
                logger.warning("failed to persist tracks", exc_info=True)
        return positioned

    # --------------------------------------------------------------- detection
    def _track_touches_geofence(self, track: Track, fence: Geofence) -> bool:
        return any(fence.contains(p.latitude, p.longitude) for p in track.points)

    def _is_whitelisted(self, track: Track) -> bool:
        if self.enrichment is not None and hasattr(self.enrichment, "is_benign"):
            try:
                ac = Aircraft(
                    icao=track.icao,
                    callsign=track.callsign,
                    registration=track.registration,
                )
                return bool(self.enrichment.is_benign(ac))
            except Exception:
                return False
        wl = {x.lower() for x in self.config.whitelist}
        return track.icao in wl or (track.registration or "").lower() in wl

    async def detect(self, window_seconds: int | None = None) -> list[Detection]:
        """Run all detectors over every active aircraft x geofence pair."""
        active = await self.store.list_active(within_seconds=300)
        results: list[Detection] = []
        night_start = self.config.night_hours.start.hour
        night_end = self.config.night_hours.end.hour
        for icao in active:
            track = await self.store.get_track(icao, window_seconds=window_seconds)
            if len(track) < 1:
                continue
            whitelisted = self._is_whitelisted(track)
            for fence in self.geofences:
                if not self._track_touches_geofence(track, fence):
                    continue
                for detector in self.detectors:
                    ctx = DetectionContext(
                        track=track,
                        geofence=fence,
                        options=self.config.detector_options.get(detector.name, {}),
                        night_start_hour=night_start,
                        night_end_hour=night_end,
                        is_whitelisted=whitelisted,
                    )
                    try:
                        for det in detector.run(ctx):
                            results.append(det)
                    except Exception:
                        logger.warning(
                            "detector %s failed on %s", detector.name, icao, exc_info=True
                        )
        return results

    # ------------------------------------------------------------- notification
    async def dispatch(self, detections: list[Detection]) -> int:
        """Persist and notify each detection. Returns count actually sent."""
        sent = 0
        for det in detections:
            image: bytes | None = None
            if self.map_renderer is not None:
                try:
                    track = await self.store.get_track(det.icao)
                    fence = next(
                        (f for f in self.geofences if f.name == det.geofence_name), None
                    )
                    image = self.map_renderer(track, fence, det)
                except Exception:
                    logger.debug("map render failed for %s", det.icao, exc_info=True)
            if self.repository is not None:
                try:
                    await self.repository.insert_detection(det)
                except Exception:
                    logger.warning("failed to persist detection", exc_info=True)
            try:
                if await self.notifier.send_detection(det, image):
                    sent += 1
                    self.recent_detections.append(det)
            except Exception:
                logger.warning("notifier failed for %s", det.icao, exc_info=True)
        # keep the digest buffer bounded
        if len(self.recent_detections) > 5000:
            self.recent_detections = self.recent_detections[-5000:]
        return sent

    async def process_once(self, window_seconds: int | None = None) -> list[Detection]:
        """One full ingest -> detect -> dispatch cycle. Returns detections sent set."""
        await self.ingest()
        detections = await self.detect(window_seconds=window_seconds)
        await self.dispatch(detections)
        return detections

    # --------------------------------------------------------------------- loop
    def stop(self) -> None:
        self._stop.set()

    async def run_forever(self) -> None:
        """Run the engine loop until :meth:`stop` is called."""
        interval = max(1, self.config.provider.poll_interval_seconds)
        logger.info(
            "engine starting: %d detectors, %d geofences, %ds interval",
            len(self.detectors),
            len(self.geofences),
            interval,
        )
        from .notifications.digest import DigestScheduler

        digest_sched = DigestScheduler(self.config.discord.digest_hour_utc)
        last_digest: datetime | None = None
        while not self._stop.is_set():
            cycle_start = utcnow()
            try:
                dets = await self.process_once()
                if dets:
                    logger.info("cycle produced %d detection(s)", len(dets))
            except Exception:
                logger.exception("engine cycle failed; continuing")
            # prune cache + maybe emit digest
            try:
                await self.store.prune()
            except Exception:
                logger.debug("prune failed", exc_info=True)
            if digest_sched.due(utcnow(), last_digest):
                await self._emit_digest()
                last_digest = utcnow()
                self._new_icaos_today.clear()
            # sleep the remainder of the interval, but stay responsive to stop()
            elapsed = (utcnow() - cycle_start).total_seconds()
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=max(0, interval - elapsed))
            except TimeoutError:
                pass
        logger.info("engine stopped")

    async def _emit_digest(self) -> None:
        from .notifications.digest import build_daily_digest

        text = build_daily_digest(
            self.recent_detections,
            tracks_summary={"new_aircraft": sorted(self._new_icaos_today)},
        )
        try:
            await self.notifier.send_digest(text)
        except Exception:
            logger.warning("failed to send digest", exc_info=True)
        # reset the rolling window for the next day
        self.recent_detections = []

    async def close(self) -> None:
        for closer in (self.provider, self.store, self.notifier, self.repository):
            if closer is not None and hasattr(closer, "close"):
                try:
                    await closer.close()
                except Exception:
                    logger.debug("close failed for %r", closer, exc_info=True)
