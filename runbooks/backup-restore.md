# Backup and restore runbook

## What data matters

- **PostgreSQL**: durable archive of `detections`, `aircraft_tracks`, and database-managed `geofences`. Back this up.
- **Config files**: `config.yaml` and `.env` define operations and secrets. Back them up securely.
- **Redis**: rolling 24h track cache (`aw:track:*`, `aw:latest:*`, `aw:active`). Useful for continuity but not the long-term record.
- **Snapshots**: optional PNG alert images in the `snapshots` volume. Preserve if needed for evidence packages.

## PostgreSQL backup

Custom-format backup from the Compose host:

```bash
docker compose exec postgres pg_dump \
  -U "${POSTGRES_USER:-airwatch}" \
  -d "${POSTGRES_DB:-airwatch}" \
  -Fc \
  -f /var/lib/postgresql/data/airwatch.dump

docker compose cp postgres:/var/lib/postgresql/data/airwatch.dump ./airwatch.dump
```

Plain SQL alternative:

```bash
docker compose exec postgres pg_dump \
  -U "${POSTGRES_USER:-airwatch}" \
  -d "${POSTGRES_DB:-airwatch}" \
  -f /var/lib/postgresql/data/airwatch.sql

docker compose cp postgres:/var/lib/postgresql/data/airwatch.sql ./airwatch.sql
```

Store backups outside the repository and protect them like operational records.

## PostgreSQL restore

1. Stop the backend to prevent writes:

   ```bash
   docker compose stop backend
   ```

2. Copy backup into the Postgres container:

   ```bash
   docker compose cp ./airwatch.dump postgres:/var/lib/postgresql/data/airwatch.dump
   ```

3. Restore custom-format backup. For a clean restore, recreate the DB or use `--clean --if-exists`:

   ```bash
   docker compose exec postgres pg_restore \
     -U "${POSTGRES_USER:-airwatch}" \
     -d "${POSTGRES_DB:-airwatch}" \
     --clean --if-exists \
     /var/lib/postgresql/data/airwatch.dump
   ```

4. Start backend and verify:

   ```bash
   docker compose start backend
   curl http://localhost:8000/health
   curl http://localhost:8000/detections?limit=1
   ```

## Redis persistence notes

Compose starts Redis with append-only persistence (`redis-server --appendonly yes`) and stores data in the `redis-data` volume. Redis data is a cache, not the canonical archive. If Redis is lost, AirWatch can continue; detectors that need historical windows regain context as new positions arrive.

## Snapshots

If snapshots are operational evidence, copy the `snapshots` volume contents during incident closeout or before destructive maintenance.
