# Deploy and upgrade runbook

## First-time Docker deploy

1. Clone the repository on the host.
2. Create runtime files:

   ```bash
   cp .env.example .env
   cp config.example.yaml config.yaml
   ```

3. Edit `config.yaml`:
   - Set provider type/options.
   - Define geofences.
   - Enable detectors.
   - Set `database.enabled: true` if you want persistence and API detections/geofences.
   - Set Discord options if needed.

4. Edit `.env`:

   ```env
   DATABASE_URL=postgresql://airwatch:airwatch@postgres:5432/airwatch
   REDIS_URL=redis://redis:6379/0
   DISCORD_BOT_TOKEN=
   DISCORD_CHANNEL_ID=
   ```

5. Build and start:

   ```bash
   docker compose up --build -d
   ```

6. Verify:

   ```bash
   docker compose ps
   curl http://localhost:8000/health
   docker compose logs --tail=100 backend
   ```

## Local smoke test before deploy

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e .
python -m airwatch -c config.example.yaml simulate --cycles 3 --no-maps -v
python -m airwatch -c config.example.yaml geofences
```

## Upgrade

1. Save current version info:

   ```bash
   git rev-parse HEAD
   docker compose ps
   ```

2. Back up PostgreSQL if persistence is enabled; see [backup-restore.md](backup-restore.md).
3. Pull or checkout the new version.
4. Review config changes against `config.example.yaml`.
5. Rebuild and restart:

   ```bash
   docker compose up --build -d
   ```

6. Verify health, logs, and a short operational cycle.

### Upgrade a PostGIS volume

AirWatch no longer uses PostGIS, and Compose now defaults to `postgres:16`. Skip
this section for new installs and when persistence was never enabled.

On a volume created with `postgis/postgis:16-3.4`, writes fail under the new
image until the extension is removed. To postpone the change, set
`POSTGRES_IMAGE=postgis/postgis:16-3.4` in `.env`; AirWatch works with either.

To switch, back up first, then run this **before** changing the image. It
permanently drops the `geom` columns, which duplicate `lat`/`lon` and the fence
fields, and anything else in the database that depends on PostGIS:

```bash
docker compose stop backend
docker compose exec -T postgres sh -c \
  'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
    "DROP EXTENSION postgis CASCADE"'
```

Then start the new image. Its newer system libraries can sort text differently,
so rebuild the indexes before restarting the backend:

```bash
docker compose up -d --wait postgres
docker compose exec -T postgres sh -c \
  'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    -c "REINDEX DATABASE" \
    -c "ALTER DATABASE \"$POSTGRES_DB\" REFRESH COLLATION VERSION"'
docker compose up --build -d
```

Versions before this change require PostGIS, so rolling back to one also means
restoring the backup under the PostGIS image.

## Rollback

1. Checkout the previous commit or release tag.
2. Restore the previous `config.yaml` if it changed.
3. Rebuild and restart:

   ```bash
   docker compose up --build -d
   ```

4. If a schema/data change must be reverted, restore PostgreSQL from backup.
5. Verify:

   ```bash
   curl http://localhost:8000/health
   docker compose logs --tail=100 backend
   ```
