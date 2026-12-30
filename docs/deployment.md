# AirWatch deployment

## Docker Compose topology

`docker-compose.yml` defines:

| Service | Image/build | Purpose |
|---|---|---|
| `postgres` | `postgis/postgis:16-3.4` | PostgreSQL with PostGIS for tracks, detections, and geofences. |
| `redis` | `redis:7-alpine` | Rolling 24h track cache, started with append-only persistence. |
| `backend` | local `Dockerfile` | Runs `python -m airwatch run --config /app/config.yaml`. |
| `discord-bot` | profile `discord` | Optional separate process running `--notifier discord`. Normally the backend owns the configured notifier. |

## First start

```bash
cp .env.example .env
cp config.example.yaml config.yaml
# edit config.yaml and .env
docker compose up --build -d
```

The backend publishes port `${AIRWATCH_API_PORT:-8000}:8000`.

## Volumes

| Volume/mount | Used by |
|---|---|
| `postgres-data:/var/lib/postgresql/data` | PostgreSQL data. |
| `redis-data:/data` | Redis AOF/RDB data. |
| `snapshots:/app/snapshots` | Alert map snapshots. |
| `./config.yaml:/app/config.yaml:ro` | Runtime config. |
| `./airwatch/db/schema.sql:/docker-entrypoint-initdb.d/00-airwatch-schema.sql:ro` | Initial database schema. |

## Health checks

- PostgreSQL uses `pg_isready` against `${POSTGRES_DB:-airwatch}`.
- Redis uses `redis-cli ping`.
- Backend waits for both health checks before starting.

Check API health:

```bash
curl http://localhost:8000/health
```

## Database enablement

Set `database.enabled: true` in `config.yaml` and provide `DATABASE_URL` in `.env`:

```env
DATABASE_URL=postgresql://airwatch:airwatch@postgres:5432/airwatch
```

The repository also calls `schema.sql` at runtime, so the schema is initialized both by the Postgres `/docker-entrypoint-initdb.d` mount on first database creation and by the backend when it connects.

Schema tables:

- `detections`
- `aircraft_tracks`
- `geofences`

PostGIS is required. Without it `schema.sql` skips `aircraft_tracks` and `geofences`, and the backend rejects the incomplete schema and runs without any persistence, including `detections`.

TimescaleDB hypertable setup is attempted only if the extension exists.

## Discord enablement

Set in `config.yaml`:

```yaml
discord:
  enabled: true
  bot_token: ENV
  channel_id: ENV
```

Set in `.env`:

```env
DISCORD_BOT_TOKEN=...
DISCORD_CHANNEL_ID=...
```

Run the backend with `--notifier discord` or rely on auto-selection when enabled and a token is present. If you use the optional split worker:

```bash
docker compose --profile discord up -d discord-bot
```

Avoid running two active Discord notifiers against the same channel unless duplicate notifications are intentional.

## Single-VPS notes

- Start with the default single backend replica.
- Keep `provider.poll_interval_seconds` at 30 seconds or higher for large feeds.
- Use geofences and provider radius filters to limit aircraft volume.
- Put the API behind a reverse proxy/TLS if exposing it beyond localhost.
- Persist and back up `postgres-data`; Redis is a rolling cache and less critical.

## Scaling notes

AirWatch has in-memory suppression state and digest buffers per backend process. Multiple backend replicas can duplicate alerts unless suppression is centralized or only one process owns notifications. For high volume, scale by narrowing provider area, increasing poll interval, using Redis, and keeping PostgreSQL on fast storage.
