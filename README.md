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

The default local path uses the mock provider, an in-memory store, and console alerts. To keep a simulation short:

```bash
python -m airwatch simulate --cycles 3 --no-maps
```

Global CLI options such as `-c/--config` must appear before the subcommand:

```bash
python -m airwatch -c config.example.yaml geofences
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

Set `discord.enabled: true`, provide `DISCORD_BOT_TOKEN` and `DISCORD_CHANNEL_ID`, then run with `--notifier discord` or allow auto-selection when a token is configured. The code defines slash commands for `/aircraft`, `/nearby`, `/detections`, `/geofence create`, and `/watchlist add`; see [docs/configuration.md](docs/configuration.md) and [runbooks/operations.md](runbooks/operations.md) for operational notes.

## Map UI

`airwatch run` also serves an interactive live map (Leaflet) showing aircraft and geofences
in real time, auto-refreshing from a `/api/state` endpoint. It needs no database — it reads
the live in-process track store.

```yaml
map:
  enabled: true
  host: tailscale       # bind only the Tailscale interface (tailnet-only); or an IP / 0.0.0.0
  interface: tailscale0
  port: 7111
  refresh_seconds: 5
```

With `host: tailscale` the UI is reachable from your tailnet (e.g. your phone) at
`http://<tailscale-ip>:7111`. Pass `--no-webmap` to disable it. Leaflet and map tiles load
from public CDNs, so the viewing device needs internet access.

## Tests

```bash
pip install -e .[dev]
pytest
```

The Makefile equivalent is:

```bash
make install
make test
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
