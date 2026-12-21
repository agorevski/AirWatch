# AirWatch map: private Linux user service

Run as the service owner, never root. This is for a standalone map, not Compose.
Use Python 3.13+, systemd --user and an approved maintenance window. Do not
overwrite an existing unit blindly: inspect its paths and preserve the original
unit, settings and state privately before migrating. Commands below assume
default XDG homes; for overrides use the same absolute paths in the unit,
user manager and shell (including XDG_STATE_HOME). The tool refuses non-private
AirWatch directories; inspect existing ownership before changing permissions.

| Location | Contents and permissions |
| --- | --- |
| `$XDG_DATA_HOME/airwatch` (default `~/.local/share/airwatch`) | 0700; releases by ID, current/previous symlinks, private backups |
| `$XDG_CONFIG_HOME/airwatch` (default `~/.config/airwatch`) | 0700; config.yaml 0600 |
| `$XDG_STATE_HOME/airwatch` (default `~/.local/state/airwatch`) | 0700; live and simulation *.sqlite3, 0600; pre-restore rescue directories |

## Provision once

Create `~/.config/systemd/user/airwatch-map.service` (0600) with:

```ini
[Unit]
Description=AirWatch private map

[Service]
Type=simple
UMask=0077
WorkingDirectory=%h/.local/state/airwatch
ExecStart=%h/.local/share/airwatch/current/bin/python -I -m airwatch -c %h/.config/airwatch/config.yaml run --no-api --no-maps
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes

[Install]
WantedBy=default.target
```

Run `systemctl --user daemon-reload`. The installer creates the working
directory. Use a trusted, tested wheelhouse containing one AirWatch wheel and
one pinned wheel per dependency for this platform. Build on a separate host
from a reviewed commit (e.g. `python -m pip wheel --wheel-dir wheelhouse .`).
Retain the wheelhouse and verify its checksums against the trusted build record;
do not rebuild from floating dependencies for recovery. Use the commit ID as
release ID, not the potentially unchanged package version.

```bash
set -eu
umask 077
ops() { python3.13 scripts/map_ops.py "$@"; }
release=2026-01-15.1     # replace with your artifact ID
ops install "$release" wheelhouse/airwatch-*.whl
```

Installation uses a separate venv, no package index and no checkout at runtime.
Repeated installs of the same wheel/ID are no-ops; changed wheels need a new ID.
Installation never activates a release. Keep the prior release and this script
available. If interrupted before wheel.sha256 is written, inspect and move the
incomplete, inactive directory aside before retrying.

## Local settings and first activation

Create a **new**, private candidate outside Git, for example with
`install -m 600 config.example.yaml ~/.config/airwatch/candidate.yaml`.
Edit privately. For a local rehearsal use synthetic data, e.g.:

```yaml
provider: {type: mock, scenario: synthetic, poll_interval_seconds: 10}
map: {enabled: true, host: 127.0.0.1, port: 7111}
database: {enabled: false}
discord: {enabled: false}
notifier: console
```

For tailnet-only access explicitly choose `host: tailscale` and the correct
interface, and limit access with tailnet ACLs. No wildcard bind is accepted.
Use absolute file paths and literal map settings; environment substitutions
must resolve identically in the shell and unit. Never commit personal settings
or print secrets. Stop all writers before changing settings; on subsequent
changes first take a backup as below.

```bash
systemctl --user stop airwatch-map
ops configure "$release" ~/.config/airwatch/candidate.yaml
ops activate "$release"
systemctl --user enable airwatch-map
```

Configure validates a private copy with the selected release's YAML loader and
provider constructor, checks the enabled private map and poll interval, then
atomically replaces config.yaml. It does not verify upstream credentials or
connectivity. Activation atomically switches current, restarts the user service,
and requires /healthz and an active unit. Failed starts attempt to revert to
the prior release with the **same settings and state**. Check
`systemctl --user status airwatch-map` and confirm expected mode, fresh positions
and history in the UI; health alone does not prove provider freshness.

## Upgrade, backup, rollback and restore

Install the next ID as above, then:

```bash
systemctl --user stop airwatch-map
ops backup before-2026-01-16
# Optional: ops configure NEW_ID /absolute/path/to/private-candidate.yaml
ops activate NEW_ID
```

Backup prints its path. It captures config.yaml and all top-level *.sqlite3 via
SQLite online backup (including committed WAL writes), checks integrity and
records SHA-256 digests. Live backups are individually consistent, not a shared
instant across files. Names cannot be reused. Copy complete backup directories
to encrypted, access-controlled off-host storage; retain at least the last
known-good snapshot until a restore drill succeeds. Checksums detect damage,
not malicious replacement. Back up external credentials, unit, artifacts,
PostgreSQL and other external data separately.

For a code-only rollback with compatible settings and schema, run
`ops rollback` (previous successful release), or `ops activate OLD_ID`.
For incompatible settings/schema or data recovery, get approval for loss of
all changes since the snapshot, then:

```bash
systemctl --user stop airwatch-map
ops restore before-2026-01-16 OLD_ID --replace
ops activate OLD_ID
```

On a fresh host first provision the unit, install OLD_ID and place the entire
trusted snapshot under `backups/` with private modes. Restore checks the manifest,
config and staged databases, then replaces the **entire** top-level SQLite set
and config. It leaves the unit stopped. Existing files and journals move into
the printed private rescue directory (config is copied); ordinary failures
attempt to undo state changes. This is not crash-atomic across files: after
interruption keep writers stopped, preserve both sets privately and repeat
from the verified snapshot. Never mix SQLite sidecars across versions. Prune
rescue copies and expired backups according to your retention policy.

Offline rehearsal from a development checkout with the project installed:
`TMPDIR=$PWD .venv/bin/python -m pytest -q scripts/test_map_ops.py`. Uses
disposable XDG homes, a synthetic wheel and SQLite fixtures, not systemd or
real settings. Rehearse actual unit startup separately on an isolated host.
