# Troubleshooting runbook

Start with a local smoke test:

```bash
. .venv/bin/activate
python -m airwatch -c config.example.yaml simulate --cycles 3 --no-maps -v
```

## No alerts firing

**Diagnosis**

- Check that detectors are enabled under `detectors:`; omitted detector keys are not built.
- Check geofence coordinates and radius/polygon order (`[lat, lon]`).
- Confirm the provider is returning positioned aircraft in the area.
- Check `provider.poll_interval_seconds`; long dwell/hover detectors need enough elapsed track time.
- Check suppression windows: `same_alert` and `same_aircraft` can hide repeated notifications.
- Use logs with `-v` or `-vv`.

**Fix**

- Broaden geofence radius or correct coordinates.
- Narrow provider feed to the geofence area or choose the correct provider endpoint.
- Reduce suppression temporarily for testing, e.g. `same_alert: 0m`, `same_aircraft: 0m`.
- Run a short simulation with known synthetic data.

## Provider auth or connectivity failures

**Diagnosis**

- `adsbexchange` requires a valid API key when the upstream endpoint requires one.
- `dump1090` requires a reachable `aircraft.json` URL.
- Engine logs show HTTP status or connection errors.

**Fix**

- Verify provider options in `config.yaml`.
- Verify network access from a host or container that can reach the provider:

  ```bash
  curl -f http://localhost:8080/data/aircraft.json
  ```

- Set `${ADSBX_API_KEY}` or provider `api_key` as appropriate.

## Redis connection failures

**Diagnosis**

- Backend logs show Redis connection errors.
- `docker compose ps redis` is unhealthy or restarting.
- `REDIS_URL` points to localhost from inside a container instead of `redis`.

**Fix**

- In Compose, use `REDIS_URL=redis://redis:6379/0`.
- Verify Redis health:

  ```bash
  docker compose exec redis redis-cli ping
  ```

- For local diagnosis, bypass Redis with `airwatch run --store memory` or `airwatch simulate`.

## PostgreSQL connection failures

**Diagnosis**

- Backend logs include `database unavailable; running without persistence`.
- `/health` is OK but `/detections` or `/geofences` returns 503.
- Postgres health check is failing.

**Fix**

- Set `database.enabled: true` and a valid `DATABASE_URL`.
- In Compose, use `postgresql://airwatch:airwatch@postgres:5432/airwatch` unless credentials changed.
- Check:

  ```bash
  docker compose ps postgres
  docker compose logs --tail=100 postgres
  ```

- `could not access file "$libdir/postgis-3"` means a volume from the old PostGIS image is running on plain PostgreSQL. Follow [the PostGIS upgrade step](deploy.md#upgrade-a-postgis-volume).

## Discord token or permission errors

**Diagnosis**

- Logs mention Discord connection, command sync, or channel availability problems.
- Alerts are generated locally but not posted to Discord.
- Bot lacks access to the target channel.

**Fix**

- Set `discord.enabled: true`, `DISCORD_BOT_TOKEN`, and `DISCORD_CHANNEL_ID`.
- Invite the bot with permissions to view/send messages and use application commands.
- If using guild command sync, set `command_guild_id` to the guild ID.
- Recreate `backend` after token changes; see [operations](operations.md#rotate-a-discord-token).

## Map/font warnings

**Diagnosis**

- Logs mention matplotlib, fonts, contextily, basemap, or tile errors.
- Alerts still send but no map snapshot is attached.

**Fix**

- Use `--no-maps` to disable map rendering.
- Install optional maps dependencies locally with `pip install -e .[maps]`.
- In Docker, the image already installs the `maps` dependencies; their wheels bundle the native geospatial libraries.
- Basemap failures are non-fatal; static lat/lon plots still render without contextily.

## High aircraft volume or poor performance

**Diagnosis**

- Engine cycle time approaches or exceeds `provider.poll_interval_seconds`.
- Redis/Postgres CPU or I/O is high.
- Alerts flood or duplicate across processes.

**Fix**

- Use provider radius filters (`lat`, `lon`, `radius_nm`) where supported.
- Reduce geofence count/size.
- Increase `provider.poll_interval_seconds`.
- Keep only one notification-owning backend process unless duplicate handling is designed.
- Ensure PostgreSQL and Redis volumes are on reliable local SSD storage.
