# AirWatch configuration reference

AirWatch loads YAML with `airwatch.config.load_config()`. If `-c/--config` is omitted, the CLI tries `config.yaml`, then `config.example.yaml`, then an all-default mock/console config.

> Shared CLI options can appear before or after the subcommand. For example,
> `python -m airwatch -c config.example.yaml geofences` and
> `python -m airwatch geofences -c config.example.yaml` are equivalent.

Configuration syntax, file access, and validated-field errors are reported on stderr
with exit code 2. Argument parsing also exits with code 2: `simulate --cycles` accepts
positive integers, `simulate --delay` accepts finite nonnegative numbers, and
`detections --limit` accepts integers from 1 through 1000. Operational failures after
loading remain runtime errors.

## Environment resolution

- Any string containing `${VAR}` is expanded from the environment; unset variables become an empty string.
- The literal `ENV`, empty value, or missing value is resolved specially for built-in secret fields:
  - `discord.bot_token` -> `DISCORD_BOT_TOKEN`
  - `discord.channel_id` -> `DISCORD_CHANNEL_ID`
  - `database.dsn` -> `DATABASE_URL`
  - `redis.url` -> `REDIS_URL`, then falls back to `redis://localhost:6379/0`
- Other keys do not infer environment variable names from `ENV`.

## Top-level keys

| Key | Default in code | Example value | Notes |
|---|---:|---|---|
| `provider` | see below | map | Data source and polling options. |
| `notifier` | unset (auto) | `console` | Loaded into `AirWatchConfig.notifier`; when unset, runtime selection uses Discord only when enabled with a token, otherwise console. |
| `discord` | enabled true, no token/channel | map | Discord notifier and slash-command settings. |
| `database` | enabled true, empty DSN | map | Repository is only created when enabled and DSN is non-empty. Example disables it. |
| `redis` | localhost URL, 24h TTL | map | Rolling track cache configuration. |
| `suppression` | `60m` / `30m` | map | Duplicate alert throttles. |
| `night_hours` | `23:00` to `05:00` | map | Used by `night_activity`. |
| `api` | `0.0.0.0:8000` | map | REST API bind host/port. |
| `map` | enabled, `0.0.0.0:7111` | map | Interactive live-map web UI bind settings. |
| `geofences` | `[]` | list | Radius or polygon monitored areas. |
| `detectors` | `{}` | map of booleans | Only detectors explicitly set true are built. The example enables all eight. |
| `detector_options` | `{}` | map | Per-detector thresholds. |
| `enrichment` | `{}` | map | FAA/OpenSky metadata enrichment. |
| `whitelist` | `[]` | list | ICAO hex IDs or registrations considered known-benign. |

## `provider`

| Key | Default | Notes |
|---|---:|---|
| `provider.type` | `mock` | One of `mock`, `dump1090`, `adsbexchange`. |
| `provider.poll_interval_seconds` | `30` | Engine loop interval and mock step increment. Minimum runtime sleep is 1 second. |
| Other keys | provider-specific | Stored as provider options. |

### Mock provider options

| Option | Default | Notes |
|---|---:|---|
| `scenario` | `synthetic` | `synthetic` or path to JSON/JSONL replay data. |
| `center` | `[47.61, -122.33]` | Optional map/list with lat/lon for synthetic data. |
| `lat`, `lon` | Seattle defaults | Alternative center fields. |
| `step` | `0` | Initial synthetic step. |
| `poll_interval_seconds` | inherited | Passed from provider config. |

### dump1090 provider options

| Option | Default | Notes |
|---|---:|---|
| `url` | `http://localhost:8080/data/aircraft.json` | dump1090/readsb/tar1090 JSON endpoint. |
| `timeout_seconds` | `10` | HTTP client timeout. |

### ADSBExchange provider options

| Option | Default | Notes |
|---|---:|---|
| `base_url` | `https://adsbexchange-com1.p.rapidapi.com/v2` | Supports literal URLs or format placeholders `{lat}`, `{lon}`, `{radius_nm}`. |
| `api_key` | empty | Adds `X-RapidAPI-Key` and `api-auth` headers when set. |
| `rapidapi_host` | parsed base URL host | Adds `X-RapidAPI-Host` when an API key is set. |
| `lat`, `lon`, `radius_nm` | unset | If all are set and the base URL has no placeholders, URL becomes `/lat/<lat>/lon/<lon>/dist/<radius_nm>/`. |
| `timeout_seconds` | `15` | HTTP client timeout. |
| `headers` | `{Accept: application/json}` | Additional HTTP headers. |

## `discord`

| Key | Default in code | Example default | Notes |
|---|---:|---:|---|
| `enabled` | `true` | `false` | Native booleans and quoted `true`/`false` are accepted. Discord is selected only when enabled and `bot_token` is non-empty, unless overridden by `--notifier`. |
| `bot_token` | `DISCORD_BOT_TOKEN` | `ENV` | Bot token. |
| `channel_id` | `DISCORD_CHANNEL_ID` | `ENV` | Optional positive decimal channel ID used for alerts and digests. |
| `digest_hour_utc` | `13` | `13` | Daily digest hour, 0-23 UTC. |
| `command_guild_id` | `null` | commented | Optional positive decimal guild ID for faster slash-command sync. |

## `database`

| Key | Default in code | Example default | Notes |
|---|---:|---:|---|
| `enabled` | `true` | `false` | Native booleans and quoted `true`/`false` are accepted. Repository creation is skipped when false. |
| `dsn` | `DATABASE_URL` or empty | `ENV` | PostgreSQL DSN, e.g. `postgresql://airwatch:pw@postgres:5432/airwatch`. |
| `retention_days` | `0` | `90` | Deletes track points and detections older than this many days, at startup and then hourly. `0` keeps everything. |

When the repository is unavailable, the engine still runs, but detections/geofences are not persisted and API endpoints other than `/health` return 503.

## `redis`

| Key | Default | Notes |
|---|---:|---|
| `url` | `REDIS_URL` or `redis://localhost:6379/0` | Used when the selected store backend is Redis. |
| `track_ttl_seconds` | `86400` | Rolling cache TTL for tracks/latest/active keys. Integer, at least 1 second. |

`simulate` forces the memory store. `run --store memory` also avoids Redis.

## `suppression`

| Key | Default | Notes |
|---|---:|---|
| `same_alert` | `60m` | Suppresses the same `detection_type:icao:geofence` key. |
| `same_aircraft` | `30m` | Suppresses any further alerts for the same ICAO. |

Durations accept minutes as integers, `m`, or hours as `h` (for example `90`, `90m`, `1.5h`). Values of zero disable that throttle. Anything else is rejected during loading.

## `night_hours`

| Key | Default | Notes |
|---|---:|---|
| `start` | `23:00` | Inclusive UTC hour used by `night_activity`. |
| `end` | `05:00` | Exclusive UTC hour. Windows may cross midnight. |

Quote times (`"23:00"`): YAML reads an unquoted `23:00` as the integer 1380, which is
rejected. A bare hour such as `23` is also accepted. Only the hour is used for detection;
minutes are accepted but currently ignored.

If `night_hours` is absent, the loader also checks `detector_options.night_activity.start/end`.

## `api`

| Key | Default | Notes |
|---|---:|---|
| `host` | `0.0.0.0` | Nonblank Uvicorn bind host. |
| `port` | `8000` | Uvicorn bind port, 1-65535. |

## `map`

The interactive live-map web UI (Leaflet) shows aircraft and geofences in real time and
auto-refreshes from `/api/state`. It works without a database, reading the live in-process
track store, and is served by `airwatch run` unless `--no-webmap` is passed.

| Key | Default | Notes |
|---|---:|---|
| `enabled` | `true` | Native booleans and quoted `true`/`false` are accepted. Start the map UI during `airwatch run`. |
| `host` | `0.0.0.0` | Nonblank bind host. The sentinel `tailscale` (or `tailnet`) binds only the configured interface. If resolution fails, the optional map does not start; it never falls back to a wildcard listener. |
| `interface` | `tailscale0` | Nonblank interface used to resolve the `tailscale` host sentinel. Use a concrete tailnet address where interface lookup is unsupported. |
| `port` | `7111` | Bind port, 1-65535. |
| `refresh_seconds` | `5` | Browser poll interval for live updates, at least 1 second. |

## `geofences`

Each geofence requires either a radius shape or a polygon:

```yaml
geofences:
  - name: Home
    lat: 47.61
    lon: -122.33
    radius_miles: 10
  - name: SitePolygon
    polygon:
      - [47.70, -122.40]
      - [47.72, -122.40]
      - [47.72, -122.37]
      - [47.70, -122.37]
```

Radius geofences may also use `center: {lat: ..., lon: ...}`.

## `detectors`

The registry contains eight detectors. With the current factory, a detector is constructed only when its `detectors.<name>` value is true. Native booleans and quoted `true`/`false` are accepted; other values are rejected.

```yaml
detectors:
  repeated_passes: true
  circular_orbit: true
  racetrack: true
  hover: true
  low_altitude: true
  long_dwell: true
  night_activity: true
  unknown_aircraft: true
```

## `detector_options`

| Detector | Option | Default | Meaning |
|---|---|---:|---|
| `repeated_passes` | `min_crossings` | `3` | Minimum outside-to-inside geofence entries. |
| `circular_orbit` | `max_radius_miles` | `3.0` | Maximum fitted orbit radius. |
| `circular_orbit` | `min_coverage_degrees` | `270.0` | Minimum accumulated angular coverage. |
| `circular_orbit` | `max_residual_miles` | `0.3` | Maximum circle-fit RMS residual. |
| `racetrack` | `min_laps` | `2` | Minimum estimated racetrack laps. |
| `racetrack` | `heading_tolerance_degrees` | `35.0` | Tolerance around each reciprocal leg. |
| `hover` | `max_speed_kt` | `25.0` | Low-speed segment threshold. |
| `hover` | `radius_miles` | `0.5` | Maximum radius around segment centroid. |
| `hover` | `min_duration_minutes` | `20.0` | Minimum sustained hover duration; code uses `>` not `>=`. |
| `low_altitude` | `max_altitude_ft` | `2500.0` | Low-altitude threshold; code uses `<`. |
| `low_altitude` | `max_speed_kt` | `120.0` | Low-speed threshold; code uses `<`. |
| `low_altitude` | `min_duration_minutes` | `15.0` | Minimum sustained duration; code uses `>` not `>=`. |
| `long_dwell` | `thresholds_minutes` | `[30, 60, 120]` | Dwell tiers. |
| `night_activity` | none | n/a | Uses `night_hours`. |
| `unknown_aircraft` | none | n/a | No tunable options. |

## `enrichment`

| Key | Default | Notes |
|---|---:|---|
| `enrichment.faa.enabled` | false unless `csv_path`/`path` is set | Enables local FAA CSV lookup. |
| `enrichment.faa.csv_path` or `path` | unset | FAA registry CSV path. |
| `enrichment.opensky.enabled` | false | Enables best-effort OpenSky metadata lookup. |

## `whitelist`

A list of ICAO hex IDs or registrations; a bare string is rejected. Quote all-digit ICAO IDs so YAML preserves leading zeros. Whitelisted detections are not dropped, but their confidence is multiplied by 0.55 and `metadata.whitelisted` is added.

```yaml
whitelist:
  - aabbcc
  - N911LF
```
