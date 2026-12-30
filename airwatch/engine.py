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
from collections import deque
from datetime import datetime, timedelta
from time import monotonic
from typing import Any

from .cache.base import TrackStore
from .config import AirWatchConfig
from .detectors.base import DetectionContext, Detector
from .geo import Geofence
from .models import Aircraft, Detection, Track, utcnow
from .notifications.base import Notifier
from .recovery import WriteRecovery

logger = logging.getLogger("airwatch.engine")

_PRUNE_INTERVAL_SECONDS = 3600.0
_PRUNE_RETRY_SECONDS = 300.0
_RETENTION_INTERVAL_SECONDS = 3600.0
_DIGEST_RETRY_SECONDS = 900.0
_MAX_NEW_ICAOS = 5000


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
        self._writes = WriteRecovery(repository)
        self.insights: Any | None = None
        self.history: Any | None = None
        self.poll_latency_ms: int | None = None
        self.poll_results: deque[bool] = deque(maxlen=120)
        self.last_poll: datetime | None = None
        self.poll_failed = False
        self.enrichment = enrichment
        self.map_renderer = map_renderer
        self.geofences = list(geofences if geofences is not None else config.geofences)
        self._stop = asyncio.Event()
        #: rolling record of detections used for the daily digest
        self.recent_detections: list[Detection] = []
        self._digest_start = 0
        #: every icao we have ever observed (for "new aircraft" digest metric)
        self._seen_icaos: set[str] = set()
        #: new aircraft not yet reported by a digest; beyond the cap only a count is kept
        self._new_icaos: set[str] = set()
        self._new_icaos_overflow = 0
        self._next_prune = 0.0

    # ----------------------------------------------------------------- ingest
    async def ingest(self) -> list[Aircraft]:
        """Fetch a snapshot from the provider and store positions."""
        started = monotonic()
        try:
            aircraft = await self.provider.get_aircraft()
        except Exception:
            self.poll_failed = True
            self.poll_results.append(False)
            raise
        finally:
            self.poll_latency_ms = round((monotonic() - started) * 1000)
        self.poll_results.append(True)
        self.last_poll = utcnow()
        self.poll_failed = False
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
                if len(self._new_icaos) < _MAX_NEW_ICAOS:
                    self._new_icaos.add(ac.icao)
                else:
                    self._new_icaos_overflow += 1
        await self._writes.insert_tracks(positioned)
        return positioned

    # --------------------------------------------------------------- detection
    def add_geofence(self, fence: Geofence) -> None:
        """Start monitoring ``fence`` from the next track evaluation.

        The list is replaced, never mutated, so worker threads iterating over
        the previous one are unaffected.
        """
        self.geofences = [*self.geofences, fence]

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
            results.extend(await asyncio.to_thread(self._evaluate, track, night_start, night_end))
        return results

    def _evaluate(self, track: Track, night_start: int, night_end: int) -> list[Detection]:
        """Run CPU-bound detectors off the event loop serving the dashboard."""
        results: list[Detection] = []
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
                    results.extend(detector.run(ctx))
                except Exception:
                    logger.warning("detector %s failed on %s", detector.name, track.icao, exc_info=True)
        return results

    # ------------------------------------------------------------- notification
    def _wants_image(self, detection: Detection) -> bool:
        try:
            return self.notifier.wants(detection)
        except Exception:
            logger.warning("notifier pre-check failed for %s", detection.icao, exc_info=True)
            return True

    async def dispatch(self, detections: list[Detection]) -> int:
        """Persist and notify each detection. Returns count actually sent."""
        sent = 0
        for det in detections:
            image: bytes | None = None
            if self.map_renderer is not None and self._wants_image(det):
                try:
                    track = await self.store.get_track(det.icao)
                    fence = next(
                        (f for f in self.geofences if f.name == det.geofence_name), None
                    )
                    image = await asyncio.to_thread(self.map_renderer, track, fence, det)
                except Exception:
                    logger.debug("map render failed for %s", det.icao, exc_info=True)
            await self._writes.insert_detection(det)
            try:
                if await self.notifier.send_detection(det, image):
                    sent += 1
                    self.recent_detections.append(det)
            except Exception:
                logger.warning("notifier failed for %s", det.icao, exc_info=True)
        # keep the digest buffer bounded
        if len(self.recent_detections) > 5000:
            self._digest_start = max(0, self._digest_start - (len(self.recent_detections) - 5000))
            self.recent_detections = self.recent_detections[-5000:]
        return sent

    async def _publish(self, aircraft: list[Aircraft], detections: list[Detection]) -> None:
        sent = await self.dispatch(detections)
        alerts = self.recent_detections[-sent:] if sent else []
        if self.history is not None:
            try:
                await asyncio.to_thread(self.history.record, aircraft, alerts)
            except Exception:
                logger.warning("failed to archive flight history", exc_info=True)
        if self.insights is not None:
            try:
                await asyncio.to_thread(self.insights.record, aircraft, alerts, self.geofences)
            except Exception:
                logger.warning("failed to record map insights", exc_info=True)

    async def process_once(self, window_seconds: int | None = None) -> list[Detection]:
        """Run one complete cycle synchronously for simulations and batch use."""
        await self._writes.retry_pending()
        aircraft = await self.ingest()
        detections = await self.detect(window_seconds=window_seconds)
        await self._publish(aircraft, detections)
        return detections

    # --------------------------------------------------------------------- loop
    def stop(self) -> None:
        self._stop.set()

    async def run_forever(self) -> None:
        """Run the engine loop until :meth:`stop` is called."""
        # Keep ordered notifications off the polling path. Apply backpressure
        # rather than discarding observations if the notifier falls behind.
        queue: asyncio.Queue[tuple[list[Aircraft], list[Detection]] | None] = asyncio.Queue(4)
        async with asyncio.TaskGroup() as group:
            group.create_task(self._publisher(queue))
            retention = group.create_task(self._enforce_retention())
            await self._poll(queue)
            retention.cancel()
            await queue.put(None)

    async def _enforce_retention(self) -> None:
        """Delete expired database rows hourly, without delaying polling."""
        days = self.config.database.retention_days
        if self.repository is None or not days:
            return
        while True:
            try:
                tracks, detections = await self.repository.delete_older_than(
                    utcnow() - timedelta(days=days)
                )
                if tracks or detections:
                    logger.info(
                        "retention removed %d track points and %d detections", tracks, detections
                    )
            except Exception:
                logger.warning("database retention failed; retrying in an hour", exc_info=True)
            await asyncio.sleep(_RETENTION_INTERVAL_SECONDS)

    async def _publisher(
        self, queue: asyncio.Queue[tuple[list[Aircraft], list[Detection]] | None]
    ) -> None:
        from .notifications.digest import DigestScheduler

        digest_sched = DigestScheduler(self.config.discord.digest_hour_utc)
        last_digest: datetime | None = None
        next_attempt = 0.0
        while (batch := await queue.get()) is not None:
            try:
                await self._publish(*batch)
                now = utcnow()
                if monotonic() >= next_attempt and digest_sched.due(now, last_digest):
                    if await self._emit_digest():
                        last_digest = now
                    else:
                        next_attempt = monotonic() + _DIGEST_RETRY_SECONDS
            except Exception:
                logger.exception("publication failed; continuing")

    async def _poll(
        self, queue: asyncio.Queue[tuple[list[Aircraft], list[Detection]] | None]
    ) -> None:
        interval = max(1, self.config.provider.poll_interval_seconds)
        logger.info(
            "engine starting: %d detectors, %d geofences, %ds interval",
            len(self.detectors),
            len(self.geofences),
            interval,
        )
        while not self._stop.is_set():
            cycle_start = monotonic()
            try:
                await self._writes.retry_pending()
                aircraft = await self.ingest()
                dets = await self.detect()
                await queue.put((aircraft, dets))
                if dets:
                    logger.info("cycle produced %d detection(s)", len(dets))
            except Exception:
                logger.exception("engine cycle failed; continuing")
            await self._prune_if_due()
            elapsed = monotonic() - cycle_start
            cooldown = getattr(self.provider, "retry_after_seconds", 0.0)
            delay = max(0.0, interval - elapsed, cooldown)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
            except TimeoutError:
                pass
        logger.info("engine stopped")

    async def _prune_if_due(self) -> None:
        """Prune at most hourly: on Redis this scans the whole keyspace."""
        if monotonic() < self._next_prune:
            return
        delay = _PRUNE_INTERVAL_SECONDS
        try:
            await self.store.prune()
        except Exception:
            delay = _PRUNE_RETRY_SECONDS
            logger.warning("track store prune failed; retrying in %ds", delay, exc_info=True)
        self._next_prune = monotonic() + delay

    async def _emit_digest(self) -> bool:
        """Send the digest, consuming the state it reports only once delivered."""
        from .notifications.digest import build_daily_digest

        # Polling continues during the send, so consume only what was reported.
        end = len(self.recent_detections)
        new_icaos = set(self._new_icaos)
        overflow = self._new_icaos_overflow
        try:
            text = build_daily_digest(
                self.recent_detections[self._digest_start:end],
                tracks_summary={
                    "new_aircraft": new_icaos,
                    "new_aircraft_count": len(new_icaos) + overflow,
                },
            )
            sent = await self.notifier.send_digest(text)
        except Exception:
            logger.warning("failed to send digest", exc_info=True)
            return False
        if not sent:
            logger.info("digest not sent; keeping its contents for the next attempt")
            return False
        self._new_icaos -= new_icaos
        self._new_icaos_overflow -= overflow
        # Keep the replay markers available across the daily digest boundary.
        self._digest_start = end
        return True

    async def close(self) -> None:
        for closer in (
            self.provider,
            self.store,
            self.notifier,
            self.enrichment,
            self.repository,
        ):
            if closer is not None and hasattr(closer, "close"):
                try:
                    await closer.close()
                except Exception:
                    logger.debug("close failed for %r", closer, exc_info=True)
