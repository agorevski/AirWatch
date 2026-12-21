# Local flight history

Map mode keeps separate SQLite archives for live and simulated flights. Use a
persistent local filesystem with WAL and hard-link support. Allow space for
about 5.5 million samples at 60 aircraft per 30-second poll, plus indexes,
detections, WAL and backup space. Keep state directories private.

Retention uses UTC observation time: 31 full days plus today. The first
sample for an ICAO and timestamp wins. Data more than one day ahead of the
host clock is ignored. Expired raw rows drain in batches (up to 1,000 per
table per poll); after downtime allow catch-up time. SQLite reuses freed
pages, so the file may not shrink. This is not a secure erasure policy.

## Backup and restore drill

Run as the service account in the application environment. Use a new output
path for each command; neither replaces existing files or SQLite sidecars.
Replace `live` with `simulation` for the mock feed.

```bash
umask 077
state="${XDG_STATE_HOME:-$HOME/.local/state}/airwatch"
source="$state/live-history.sqlite3"
backup="/srv/airwatch-backups/live-$(date -u +%Y%m%dT%H%M%SZ).sqlite3"
python -m airwatch.history backup "$source" "$backup"
python -m airwatch.history restore "$backup" "$state/drill.sqlite3"
python -m sqlite3 "$state/drill.sqlite3" 'SELECT max(day), sum(samples) FROM daily;'
```

The backup directory must already exist. Online backup includes committed WAL
data. Both operations check the history schema version and SQLite integrity.
Compare the drill's counts and last date against a known baseline, then
remove the drill copy. Protect backups separately and expire them according
to local policy. Do not copy an active SQLite file directly.

For recovery, stop the service and preserve the old file **and any sidecars**
as a set outside the active path. Restore to the now-empty original path
instead of the drill path. Restart and verify a known historical replay.
Startup applies pending schema migrations transactionally and rejects newer
versions. Back up before upgrades. To roll back, stop the service, move the
new set aside and restore the pre-upgrade backup with the matching release.
This does not restore Redis, dashboard insights or the optional
[PostgreSQL archive](backup-restore.md).
