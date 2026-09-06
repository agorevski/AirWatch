# Backup and restore runbook

This procedure assumes a Bash-compatible shell on the Compose host. A restore can
overwrite data. Rehearse it in an isolated Compose project first; do not restore
to an operational database without explicit approval.

## What data matters

- **PostgreSQL**: durable `detections`, `aircraft_tracks`, and database-managed
  `geofences`. This is the canonical archive.
- **Config files**: `config.yaml` and `.env` define operations and secrets. Back
  them up separately in access-controlled storage; do not put them in the
  database archive or an incident ticket.
- **Redis**: rolling track cache (`aw:track:*`, `aw:latest:*`, `aw:active`).
  Redis is useful for continuity, but is not the canonical archive.
- **Snapshots**: optional PNG alert images in the `snapshots` volume. Preserve
  them separately if they are operational evidence.

## 1. Preflight and create a backup

1. Open a private recovery record and record the operator, date/time,
   application revision, Compose project/host, intended database, and reason.
2. Confirm the database container is healthy and identify the archive directory.
   The directory must be outside the repository and outside Docker volumes:

   ```bash
   docker compose ps postgres
   BACKUP_DIR=/srv/airwatch-backups
   BACKUP_FILE="$BACKUP_DIR/airwatch-$(date -u +%Y%m%dT%H%M%SZ).dump"
   test -d "$BACKUP_DIR" && test -w "$BACKUP_DIR"
   ```

3. Create a custom-format archive. `-T` makes the command noninteractive. The
   single quotes ensure the database name and user are read from the running
   Postgres container, not incorrectly inferred from the host shell or Compose
   `.env` file:

   ```bash
   if ! docker compose exec -T postgres sh -c \
     'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$BACKUP_FILE"
   then
     rm -f "$BACKUP_FILE"
     exit 1
   fi
   if ! test -s "$BACKUP_FILE"; then
     rm -f "$BACKUP_FILE"
     exit 1
   fi
   ```

   If `pg_dump` fails, delete the incomplete host file and stop. Do not label it
   a backup. Restrict the completed archive according to local policy.

4. Verify that PostgreSQL can read the archive inventory:

   ```bash
   if ! docker compose exec -T postgres pg_restore --list \
     < "$BACKUP_FILE" >/dev/null
   then
     echo "Archive inventory validation failed" >&2
     exit 1
   fi
   ```

   Record the archive path, size, timestamp, and verification result privately.
   Inventory readability detects a wrong/corrupt format, but it is not a restore
   rehearsal.

## 2. Rehearse in an isolated Compose project

Use synthetic data when testing the procedure. If a protected operational
archive is required, perform the drill only in an equivalently protected
environment.

1. In a private operations workspace outside this repository, create
   `restore-drill.compose.yml`:

   ```yaml
   services:
     postgres:
       image: postgis/postgis:16-3.4
       environment:
         POSTGRES_USER: ${DRILL_POSTGRES_USER:-airwatch}
         POSTGRES_PASSWORD: ${DRILL_POSTGRES_PASSWORD:?set DRILL_POSTGRES_PASSWORD}
         POSTGRES_DB: ${DRILL_POSTGRES_DB:-airwatch}
       volumes:
         - drill-postgres-data:/var/lib/postgresql/data
         - ${BACKUP_FILE:?set BACKUP_FILE}:/backup/airwatch.dump:ro
       healthcheck:
         test:
           - CMD-SHELL
           - pg_isready -U "$${POSTGRES_USER}" -d "$${POSTGRES_DB}"
         interval: 2s
         timeout: 5s
         retries: 30

   volumes:
     drill-postgres-data:
   ```

2. Export `BACKUP_FILE` as the absolute archive path and export the drill
   password without printing it or storing it in shell history. Compose
   interpolation only receives exported shell variables. Start only the
   isolated database. The distinct project name creates a distinct network and
   volume; this file has no AirWatch writer service and publishes no database
   port:

   ```bash
   export BACKUP_FILE=/srv/airwatch-backups/airwatch-YYYYMMDDTHHMMSSZ.dump
   export DRILL_POSTGRES_PASSWORD
   DRILL='docker compose -p airwatch-restore-drill -f restore-drill.compose.yml'
   $DRILL up -d --wait postgres
   $DRILL ps
   ```

3. Confirm the archive again, then restore transactionally:

   ```bash
   $DRILL exec -T postgres pg_restore --list /backup/airwatch.dump >/dev/null
   $DRILL exec -T postgres sh -c \
     'pg_restore --exit-on-error --single-transaction --no-owner --no-privileges \
       -U "$POSTGRES_USER" -d "$POSTGRES_DB" /backup/airwatch.dump'
   ```

   `--exit-on-error` prevents later errors from being hidden, and
   `--single-transaction` prevents a failed small, single-database restore from
   being accepted as partially successful. Do not combine this procedure with
   `--jobs` (parallel restore) or `--create`; those modes require a separately
   designed transaction and target-creation strategy.

4. Validate content, not just process health. Adapt table and seed checks to the
   archive's known baseline:

   ```bash
   $DRILL exec -T postgres sh -c \
     'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
       "SELECT extversion FROM pg_extension WHERE extname = '\''postgis'\'';"'
   $DRILL exec -T postgres sh -c \
     'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
       "SELECT count(*) FROM detections;
        SELECT count(*) FROM aircraft_tracks;
        SELECT count(*) FROM geofences;"'
   ```

   Also query a known synthetic detection by its expected stable identifier or
   unique field. A health check or an HTTP 200 alone does not prove restoration.

5. Record pass/fail, archive timestamp, validated counts/seed, and recovery
   duration. Then remove only the isolated drill project and its volume:

   ```bash
   $DRILL down --volumes
   ```

## 3. Approved restore to an operational target

Do not continue until the rehearsal passed and an authorized approver has
confirmed, in the private recovery record, the exact Compose project/host,
database target, archive, maintenance window, and expected data-loss boundary.

1. Immediately before the maintenance window, create and verify a fresh backup
   using the preflight procedure above. Keep both the recovery archive and fresh
   pre-restore archive off-volume.
2. Record active services before stopping anything:

   ```bash
   RECOVERY_DIR=/srv/airwatch-recovery-records
   ACTIVE_FILE="$RECOVERY_DIR/active-services-$(date -u +%Y%m%dT%H%M%SZ).txt"
   docker compose ps --services --status running | tee "$ACTIVE_FILE"
   ```

   Identify every database writer, including separately deployed importers or
   workers not declared in this Compose file. In this repository, `backend` is a
   writer and the optional `discord-bot` profile also runs `airwatch run`.

3. Stop only writers that were active. Do not start an inactive profile merely
   to stop it:

   ```bash
   grep -qx backend "$ACTIVE_FILE" &&
     docker compose stop backend
   grep -qx discord-bot "$ACTIVE_FILE" &&
     docker compose --profile discord stop discord-bot
   ```

   Stop any separately deployed writers with their deployment mechanism. Verify
   that no writer remains before proceeding. Keep PostgreSQL running.

4. Reconfirm the target and approval immediately before the destructive command.
   Verify the approved host archive again without copying it into the database
   volume:

   ```bash
   docker compose exec -T postgres pg_restore --list \
     < "$BACKUP_FILE" >/dev/null
   ```

5. **Destructive step:** after the explicit target confirmation, replace objects
   in the selected database:

   ```bash
   docker compose exec -T postgres sh -c \
     'pg_restore --clean --if-exists --exit-on-error --single-transaction \
       --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
     < "$BACKUP_FILE"
   ```

   If this command or any validation fails, stop immediately, preserve logs, and
   keep every writer stopped. Do not chain a restart to the restore command and
   do not report partial results as success.

## 4. Validate and conditionally restart

Run database validation while writers remain stopped:

```bash
docker compose exec -T postgres sh -c \
  'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
    "SELECT extversion FROM pg_extension WHERE extname = '\''postgis'\'';
     SELECT count(*) FROM detections;
     SELECT count(*) FROM aircraft_tracks;
     SELECT count(*) FROM geofences;"'
```

Confirm expected counts and a known seeded record from the approved archive.
Only after all checks pass and the approver accepts the result, restart services
that appear in the saved active-service list:

```bash
grep -qx backend "$ACTIVE_FILE" &&
  docker compose start backend
grep -qx discord-bot "$ACTIVE_FILE" &&
  docker compose --profile discord start discord-bot
docker compose ps
curl --fail http://localhost:8000/health
curl --fail 'http://localhost:8000/detections?limit=1'
```

An originally inactive profile remains inactive. Application checks supplement,
but do not replace, the database content checks. Record the result, recovery
duration, approver, and any follow-up privately.

## Recovery drill checklist

- Operator and approver
- Drill/restore date and application revision
- Source backup timestamp, protected location, and inventory result
- Confirmed target Compose project/host/database
- Previously active writers and stop/restart result
- Expected table counts, known synthetic record, and PostGIS result
- Pass/fail, failure diagnostics, and recovery duration

Do not commit completed recovery records, secrets, archive contents, or real
aircraft records to this repository.

## Redis and snapshots

Compose starts Redis with append-only persistence in the `redis-data` volume.
Loss of Redis removes cache context, not the canonical PostgreSQL archive;
history-dependent detectors rebuild context as positions arrive.

If snapshots are evidence, copy the `snapshots` volume contents to protected
off-host storage before destructive maintenance or during incident closeout.
