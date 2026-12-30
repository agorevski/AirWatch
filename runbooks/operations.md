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

If database persistence is disabled, `/health` still returns 200, while
`/geofences` and `/detections` return 503.

## Logs

```bash
docker compose logs -f backend
docker compose logs --tail=200 postgres
docker compose logs --tail=200 redis
```

Use `-v` or `-vv` in local CLI runs for info/debug logging.

## Refresh environment variables

Compose resolves `.env` values when it creates a container. `docker compose
restart` restarts the existing container with its old environment; it does not
load changed values. Recreate only active services that consume the changed
variable. Expect brief downtime; the commands below retain the PostgreSQL,
Redis, and snapshot named volumes and do not recreate dependencies.

Before changing anything, record which AirWatch processes are active:

```bash
docker compose ps --services --status running
```

### Rotate a Discord token

1. Create or reset the bot token in Discord Developer Portal according to the
   organization's credential procedure.
2. Update `DISCORD_BOT_TOKEN` in `.env` using an approved secret-editing method.
   Do not print the token, dump container environments, or render expanded
   Compose configuration into logs.
3. Recreate each **already active** consumer:

   Default topology, where `backend` runs the configured notifier:

   ```bash
   docker compose up -d --no-deps --force-recreate backend
   ```

   If `discord-bot` was already listed as running for an intentionally enabled
   split profile:

   ```bash
   docker compose --profile discord up -d --no-deps --force-recreate discord-bot
   ```

   Do not run the profile command when `discord-bot` was inactive; doing so
   enables another notifier rather than refreshing an existing one. If both
   services intentionally consume the changed value, recreate both. For other
   environment changes, apply the same rule to every active consumer and leave
   unrelated services untouched.

4. Confirm container state, connection status in logs, and expected Discord
   functionality without exposing the token:

   ```bash
   docker compose ps
   docker compose logs --tail=100 backend
   # Only when the split worker was already active:
   docker compose --profile discord logs --tail=100 discord-bot
   ```

   A rejected token is logged at startup as `Discord bot stopped with an error`.
   The rest of AirWatch keeps running, so check for this line explicitly.

An environment refresh is not a database credential migration. In particular,
changing `POSTGRES_PASSWORD` and recreating `postgres` does not change the
password of an existing role in the persistent database. Database credential
rotation requires a separately approved database procedure and coordinated
consumer updates; it is outside this runbook.

### Rehearse environment refresh safely

In a disposable Compose project, use an innocuous marker variable rather than a
real token. Record the marker inside the disposable test container, change the
marker in its environment file, and demonstrate that `restart` retains the old
value while `up -d --no-deps --force-recreate <active-service>` loads the new
value. Confirm that named-volume data survives, unrelated services are not
recreated, and an inactive profile remains inactive. Do not perform this
rehearsal against live AirWatch services.

## Reload bind-mounted configuration

`config.yaml` is bind-mounted into `backend` and `discord-bot`. Unlike an
environment change, editing this host file changes what the existing container
can read. AirWatch loads configuration at process startup, so restart only the
active processes that need the changed YAML; container recreation is not
required.

### Adjust geofences

Edit `config.yaml`, sanity-check it, and restart the active backend:

```bash
python -m airwatch -c config.yaml geofences
docker compose restart backend
```

If an intentionally enabled `discord-bot` process was also active and must load
the same YAML change, restart that existing profile service too:

```bash
docker compose --profile discord restart discord-bot
```

Do not run the profile command for an inactive service.

When the repository is enabled, database-managed geofences can be inspected and
managed through the API:

```bash
curl http://localhost:8000/geofences
curl -X POST http://localhost:8000/geofences \
  -H 'Content-Type: application/json' \
  -d '{"name":"Site","center_lat":47.61,"center_lon":-122.33,"radius_miles":5}'
curl -X DELETE http://localhost:8000/geofences/1
```

The running detection engine uses its in-memory `config.geofences` list. API
geofence persistence supports management/API consumers but does not update that
already-loaded list.

The Discord `/geofence create` command does take effect immediately, but only in
the process whose bot handled it; a separate `backend` or `discord-bot` process
is not updated. The fence is also stored when the repository is enabled, but the
engine does not load stored geofences at startup. Add it to `config.yaml` to keep
it across restarts.

### Adjust detectors

Edit `detectors:` or `detector_options:` in `config.yaml`, then sanity-check the
configuration and restart the active backend:

```bash
python -m airwatch -c config.yaml simulate --cycles 3 --no-maps -v
docker compose restart backend
```

Restart an already active split-profile process only if it must load the same
configuration change. Verify logs and expected detector behavior after restart.
