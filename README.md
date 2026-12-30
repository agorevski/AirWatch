# AirWatch

AirWatch is a self-hosted OSINT aircraft activity monitoring platform for Python 3.13 that ingests ADS-B-style aircraft feeds, builds recent tracks, detects notable activity near configured geofences, and emits console or Discord alerts with optional REST/API and PostgreSQL persistence.

## Table of contents

- [Features](#features)
- [Architecture](#architecture)
- [Quickstart](#quickstart)
- [CLI commands](#cli-commands)
- [Configuration](#configuration)
- [Detectors](#detectors)
- [Discord alerts](#discord-alerts)
- [Tests](#tests)
- [Project layout](#project-layout)
- [License](#license)

## Features

- Local zero-dependency simulation path: mock provider, in-memory track store, console notifier.
- Providers for mock/synthetic data, dump1090/readsb/tar1090 JSON, and ADSBExchange-compatible HTTP APIs.
- Radius and polygon geofences.
- Eight detector plugins for loitering, repeated passes, orbits, racetrack patterns, low/slow flight, night activity, and unknown aircraft.
- Rolling Redis track cache plus optional PostgreSQL/PostGIS archive.
- FastAPI REST API for health, geofences, and detections when the database repository is enabled.
- Interactive live map web UI (Leaflet) with optional tailnet-only binding.
- Console alerts, optional map snapshots, duplicate suppression, and daily digest formatting.

## Architecture

```text
 ADS-B providers
 mock | dump1090 | adsbexchange
          |
          v
   ingestion + optional enrichment
          |
          v
 Redis or memory rolling track cache (default TTL: 24h)
          |
          v
 detection engine loop (default poll interval: 30s)
          |
          +--------------------+
          |                    |
          v                    v
 PostgreSQL/PostGIS       notification sink
 tracks + detections      console or Discord
          |
          v
      REST API
```

See [docs/architecture.md](docs/architecture.md) for component details.

## Quickstart

### Local simulation: no Discord, Redis, or Postgres

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e .
python -m airwatch simulate
python -m airwatch geofences
```

`simulate` uses the mock provider, an in-memory store, and console alerts even with a live configuration. It skips PostgreSQL and OpenSky, and renders snapshots without downloading map tiles. A configured mock replay file is used unless you pass `--synthetic`.

To keep a simulation short:

```bash
python -m airwatch simulate --cycles 3 --no-maps
```

Shared CLI options such as `-c/--config` and `-v` may appear before or after the
subcommand. These equivalent forms are both supported:

```bash
python -m airwatch -c config.example.yaml geofences
python -m airwatch geofences -c config.example.yaml
```

### Docker Compose

```bash
cp .env.example .env
cp config.example.yaml config.yaml
docker compose up --build
```

Compose starts PostGIS PostgreSQL, Redis, and the backend. Enable database persistence in `config.yaml` to make the REST geofence/detection endpoints usable.

## CLI commands

| Command | Purpose | Key flags |
|---|---|---|
| `airwatch run` | Run the live monitoring loop, REST API, and map UI. | `--notifier {console,discord,null}`, `--store {memory,redis}`, `--no-api`, `--no-webmap`, `--no-maps` |
| `airwatch simulate` | Run the full pipeline locally over synthetic/mock data. | `--cycles`, `--delay`, `--synthetic`, `--no-maps` |
| `airwatch detections` | Query stored detections from PostgreSQL. | `--type`, `--icao`, `--limit` |
| `airwatch geofences` | List geofences from the loaded config file. | global `-c/--config` |
| `airwatch version` | Print the package version. | none |

Global flags: `-c/--config PATH`, `-v` for info logging, `-vv` for debug logging.

## Configuration

Start from:

```bash
cp config.example.yaml config.yaml
```

Secrets can use `${VAR}` placeholders or the literal `ENV` for the built-in secret fields. The built-in environment variables are `DISCORD_BOT_TOKEN`, `DISCORD_CHANNEL_ID`, `DATABASE_URL`, and `REDIS_URL`.

Read the exhaustive reference in [docs/configuration.md](docs/configuration.md).

## Detectors

AirWatch includes these detector keys:

- `repeated_passes`
- `circular_orbit`
- `racetrack`
- `hover`
- `low_altitude`
- `long_dwell`
- `night_activity`
- `unknown_aircraft`

See [docs/detectors.md](docs/detectors.md) for logic, thresholds, and confidence scoring.

## Discord alerts

Set `discord.enabled: true`, provide `DISCORD_BOT_TOKEN` and `DISCORD_CHANNEL_ID`, then run with `--notifier discord` or allow auto-selection when a token is configured. The bot defines slash commands for `/aircraft`, `/nearby`, `/detections`, `/geofence create`, and `/watchlist add`; commands whose backing service is not available in the current configuration report that explicitly. See [docs/configuration.md](docs/configuration.md) and [runbooks/operations.md](runbooks/operations.md) for operational notes.

## Map UI

The dashboard uses a shared `/api/stream` event stream with `/api/state` polling
as a fallback. No external database is required. The header separates simulation from live mode, last
successful provider poll from browser connection errors, and flags late or failed polls.
Individual positions show their observation age. A successful poll can return no aircraft.

- **Map views** include satellite imagery (Esri), a heatmap and a radar-style plot.
  The optional sweep is decorative; positions come from the feed, not a radar sensor.
- **Traffic** filters by area, aircraft type, altitude and speed. Select a flight for
  its altitude-colored trail, charts and replay. Choose a UTC end time and up to 24 hours
  per request. The track endpoint combines current points, [local history](runbooks/history.md)
  (31 full UTC days plus today) and PostgreSQL when enabled.
- **My Sky** collects aircraft records from that local archive. Open Profile for
  bearing, speed, follow mode and previous visits. Favorites and notes stay in the
  browser. Optional `enrichment.sky_catalog` points to a local JSON file keyed by
  lowercase ICAO. Example: `{"abc123":{"model":"Example","photo":"example.jpg","credit":"Owner","license":"CC BY 4.0"}}`.
  Optional text fields include `manufacturer`, `year`, `operator`, `country` and `registration`.
  Put licensed images next to the catalog and restart. No external photo lookup is required.
- **Weather** requests reporting stations from NOAA Aviation Weather using a rounded
  search area and radar frames from RainViewer. Replay can only show precipitation
  within the provider's available time range. Not for flight planning or navigation.
- **Detections** provides event locations and replay. Feedback and display preferences
  are local to this browser. Use Settings to enable the alert chime.
- **Insights** starts collecting when the map is enabled. Local SQLite summaries cover
  28 UTC days under `$XDG_STATE_HOME/airwatch` (default `~/.local/state/airwatch`),
  separated by simulation/live mode. Use different state directories for independent
  deployments. These summaries are not backfilled from PostgreSQL. Historical comparisons
  need observed hours; a gap of 30 minutes starts a new visit.

Settings shows poll duration and success rate over the latest 120 attempts. Live sources
reject positions older than 60 seconds by default when position age is known. A missing
age means the timestamp is receipt time. See `config.example.yaml` for optional independent
failover and backoff. A valid empty feed is not a failure.

For near-live tracking on the [adsb.fi public area endpoint](https://github.com/adsbfi/opendata),
set `provider.poll_interval_seconds: 5` and `map.refresh_seconds: 1`. Use only where
the source permits that polling rate. The browser advances dashed markers along the
reported ground track at constant speed for at most 10 seconds from the fix.
Turns and speed changes can cause errors. Disable estimation in Settings to see
only reported positions. Predictions never enter alerts, analytics or replay.

Failed PostgreSQL writes are retried up to three times on subsequent cycles, with a
10,000-row in-memory limit. Pending retries do not survive a restart.

```yaml
map:
  enabled: true
  host: tailscale       # bind only the Tailscale interface (tailnet-only); or an IP / 0.0.0.0
  interface: tailscale0
  port: 7111
  refresh_seconds: 5
```

With `host: tailscale` the UI is reachable from your tailnet (e.g. your phone) at
`http://<tailscale-ip>:7111`. If the configured interface cannot be resolved, the map UI
does not start rather than broadening the bind to all interfaces; configure a concrete
tailnet address on unsupported platforms. Monitoring and the REST API continue. Pass
`--no-webmap` to disable the map. Leaflet and map tiles load from public CDNs, so the
viewing device needs internet access.

For PWA installation and the offline screen, use a trusted **HTTPS** origin (for
example, a tailnet-only HTTPS reverse proxy) or localhost. Plain HTTP on a tailnet
IP works as a dashboard but is not a secure browser context. The service worker
does not cache aircraft data. See the [map operations runbook](runbooks/map-ops.md)
for versioned releases, validated configuration, backups and rollback.

## Tests

For the mobile interaction test, install `pip install -e '.[dev,browser]'` and
`python -m playwright install chromium --only-shell`. It loads Leaflet from the CDN.

Create and activate a Python 3.13 virtual environment. On POSIX shells:

```bash
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest tests scripts/test_map_ops.py
python -m ruff check .
python -m mypy airwatch
python scripts/verify_artifact.py
```

On PowerShell:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest
python -m ruff check .
python -m mypy airwatch
python scripts\verify_artifact.py
```

The artifact check builds a fresh wheel, confirms that `schema.sql` and the web
HTML are present, installs it with runtime dependencies into a temporary virtual
environment, and verifies the installed import, resources, and `version` CLI
outside the source checkout. It does not publish the wheel.

`scripts/test_map_ops.py` covers the Linux map service tooling and needs a POSIX
system, so the PowerShell commands omit it.

The Makefile equivalents are:

```bash
make install
make test
make lint
make artifact
```

## Project layout

```text
airwatch/
  api/             FastAPI app and schemas
  cache/           in-memory and Redis track stores
  db/              PostgreSQL repository and schema.sql
  detectors/       detector plugin implementations
  enrichment/      FAA/OpenSky/whitelist enrichment
  maps/            static PNG track snapshots
  notifications/   console, Discord, suppression, digest
  providers/       mock, dump1090, ADSBExchange providers
  config.py        config/env loading
  engine.py        ingest/detect/dispatch loop
  main.py          CLI
docs/              architecture, config, detector, API, deployment docs
runbooks/          operational procedures
```

## License

MIT, as declared in `pyproject.toml`.
