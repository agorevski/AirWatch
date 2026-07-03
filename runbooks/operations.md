# Operations runbook

## Start, stop, restart

```bash
docker compose up -d
docker compose stop backend
docker compose restart backend
docker compose down
```

For local simulation:

```bash
. .venv/bin/activate
python -m airwatch -c config.example.yaml simulate --cycles 3 --no-maps -v
```

## Health checks

```bash
docker compose ps
curl http://localhost:8000/health
```

Expected health response:

```json
{"status":"ok","version":"0.1.0","time":"2026-06-25T06:00:00Z"}
```

If database persistence is disabled, `/health` still returns 200, while `/geofences` and `/detections` return 503.

## Logs

```bash
docker compose logs -f backend
docker compose logs --tail=200 postgres
docker compose logs --tail=200 redis
```

Use `-v` or `-vv` in local CLI runs for info/debug logging.

## Rotate Discord token

1. Create or reset the bot token in Discord Developer Portal.
2. Update `.env`:

   ```env
   DISCORD_BOT_TOKEN=new-token
   ```

3. Restart the notifier process:

   ```bash
   docker compose restart backend
   # or, if using the split profile:
   docker compose --profile discord restart discord-bot
   ```

4. Watch logs for Discord connection or permission errors.

## Adjust geofences

### Config-driven geofences

Edit `config.yaml`, then restart the backend:

```bash
docker compose restart backend
```

Verify the loaded file locally if needed:

```bash
python -m airwatch -c config.yaml geofences
```

### API/database geofences

When the repository is enabled:

```bash
curl http://localhost:8000/geofences
curl -X POST http://localhost:8000/geofences \
  -H 'Content-Type: application/json' \
  -d '{"name":"Site","center_lat":47.61,"center_lon":-122.33,"radius_miles":5}'
curl -X DELETE http://localhost:8000/geofences/1
```

Note: the running detection engine uses its in-memory `config.geofences` list; restart after config edits. API geofence persistence is useful for management/API consumers but does not automatically update the already-running engine's config list.

## Adjust detectors

Edit `detectors:` or `detector_options:` in `config.yaml`, then restart:

```bash
docker compose restart backend
```

Use `python -m airwatch simulate --cycles 3 --no-maps -v` with a local config to sanity-check detector behavior.
