# AirWatch architecture

## Components

AirWatch is an asyncio Python service built around small interfaces:

```text
Provider -> DetectionEngine.ingest() -> TrackStore -> DetectionEngine.detect()
     -> Detector plugins -> Repository + Notifier -> REST/API consumers
```

### Providers

Provider implementations in `airwatch/providers/` implement `AircraftProvider.get_aircraft()` and return `Aircraft` state vectors. Current providers are:

- `mock`: deterministic synthetic data or JSON/JSONL replay.
- `dump1090`: local dump1090/readsb/tar1090 `aircraft.json`.
- `adsbexchange`: ADSBExchange-compatible HTTP JSON API.

### Ingestion

`DetectionEngine.ingest()` fetches aircraft, drops entries without positions, applies optional enrichment, writes positions to the track store, records new ICAOs for the digest, and persists track points when a PostgreSQL repository is available.

### Rolling cache and archive

The track store reconstructs recent per-aircraft tracks for detectors:

- `InMemoryTrackStore` is used by local simulation and tests.
- `RedisTrackStore` stores `aw:track:<icao>` sorted sets, `aw:latest:<icao>` records, and `aw:active`; the default TTL is 86,400 seconds (24h).
- Database persistence is optional. When enabled, the full repository requires
  PostGIS plus `aircraft_tracks`, `detections`, and `geofences` to resolve in
  the configured connection's search path. Startup verifies these capabilities
  after schema initialization; an incomplete schema is rejected and the
  service uses its existing warning/no-persistence fallback, including for
  deployments that previously retained detections-only storage.
- TimescaleDB remains optional. Without it, a ready PostgreSQL/PostGIS
  repository stores `aircraft_tracks` as a plain PostgreSQL table.

### Detection loop

`DetectionEngine.run_forever()` runs until stopped. Each cycle:

1. Ingest aircraft.
2. List aircraft active in the last 300 seconds.
3. Reconstruct each track.
4. Skip geofences the track never touches.
5. Run every enabled detector for each `(track, geofence)` pair.
6. Persist and notify detections.
7. Prune expired cache entries, at most hourly (a failed prune is logged and retried after five minutes).
8. Send the daily digest when due. An unsent digest keeps its contents and is retried no more than every 15 minutes.

The loop interval is `provider.poll_interval_seconds`, defaulting to 30 seconds and clamped to at least one second.

### Notification engine

Notifiers implement `send_detection()` and optional `wants()` and `send_digest()`. Every detection is persisted and passed to `send_detection()`, which decides whether to send it; `wants()` is a side-effect-free hint that lets the engine skip rendering maps for alerts that would be suppressed.

- `ConsoleNotifier` prints alerts and saves PNG snapshots under `snapshots/` when map rendering produced an image.
- `DiscordNotifier` builds Discord embeds, sends optional PNG attachments, registers slash commands, and sends digest text.
- `NullNotifier` records detections in memory for tests/disabled output.

`AlertSuppressor` throttles duplicate alerts by detection key and by aircraft ICAO.

### REST API

The FastAPI app exposes `/health`, `/geofences`, and `/detections`. `/health` works without a database. Geofence and detection endpoints depend on a repository and return HTTP 503 when the repository is not configured.

## Domain model

- `Aircraft`: one provider snapshot for an ICAO, with callsign/registration, position, altitude, speed, heading, vertical rate, type, source, and timestamp.
- `TrackPoint`: one timestamped position derived from an aircraft snapshot.
- `Track`: an ordered list of `TrackPoint` objects for one ICAO, plus current callsign/registration.
- `Detection`: detector result with type, ICAO, confidence, first/last seen, geofence, aircraft fields, location, title, summary, and metadata.
- `Geofence`: named radius or polygon region with `contains(lat, lon)`.

## Detector plugins

Detector classes extend `Detector` and receive a `DetectionContext`:

- `track`: one aircraft track.
- `geofence`: the region being evaluated.
- `options`: per-detector config.
- `night_start_hour` / `night_end_hour`: configured night window.
- `is_whitelisted`: true when the aircraft is known benign.

Detectors are pure: they do no I/O and return zero or more `Detection` objects. `build_detectors()` constructs detectors enabled in the `detectors:` config map and injects `detector_options:`.

## Confidence convention

Every detection confidence is an integer from 0 to 100. Detector formulas compute a score from threshold overage, pattern quality, duration, or completeness; `clamp_confidence()` clamps the final value. When an aircraft is whitelisted, `build_detection()` multiplies confidence by 0.55 and adds `metadata.whitelisted: true`.
