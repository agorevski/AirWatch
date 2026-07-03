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
