"""Configuration loading for AirWatch.

Loads a YAML config file, expands ``ENV`` / ``${VAR}`` references from the
environment, and exposes typed accessor objects. Designed so that secrets
(Discord token, DB password) live only in environment variables.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import time
from typing import Any

import yaml

from .geo import Geofence

_ENV_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)\}")


def _expand_env(value: Any) -> Any:
    """Recursively expand env references in a loaded config structure.

    Rules:
    - The literal string ``ENV`` means "read a same-named var" is NOT assumed;
      instead callers use ``${VAR}`` placeholders. However, to match the
      documented config (``bot_token: ENV``) we also resolve a bare ``ENV`` by
      leaving it to typed accessors that know the env var name.
    - ``${VAR}`` is replaced by ``os.environ['VAR']`` (empty string if unset).
    """
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    if isinstance(value, str):
        def repl(m: re.Match[str]) -> str:
            return os.environ.get(m.group(1), "")
        return _ENV_PATTERN.sub(repl, value)
    return value


def _parse_time(value: str | None, default: time) -> time:
    if not value:
        return default
    parts = str(value).split(":")
    hh = int(parts[0])
    mm = int(parts[1]) if len(parts) > 1 else 0
    return time(hour=hh, minute=mm)


@dataclass(slots=True)
class ProviderConfig:
    type: str = "mock"
    poll_interval_seconds: int = 30
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class DiscordConfig:
    bot_token: str = ""
    channel_id: str = ""
    enabled: bool = True
    digest_hour_utc: int = 13  # 13:00 UTC daily digest by default
    command_guild_id: str | None = None


@dataclass(slots=True)
class DatabaseConfig:
    dsn: str = ""
    enabled: bool = True


@dataclass(slots=True)
class RedisConfig:
    url: str = "redis://localhost:6379/0"
    track_ttl_seconds: int = 24 * 3600


@dataclass(slots=True)
class SuppressionConfig:
    same_alert_minutes: int = 60
    same_aircraft_minutes: int = 30


@dataclass(slots=True)
class NightHours:
    start: time = time(23, 0)
    end: time = time(5, 0)


@dataclass(slots=True)
class MapConfig:
    """Interactive live-map web UI settings.

    ``host`` accepts a literal IP/hostname, ``0.0.0.0`` for all interfaces, or the
    sentinel ``tailscale`` to bind only the Tailscale interface (``interface``) so the
    UI is exposed solely on the tailnet.
    """

    enabled: bool = True
    host: str = "0.0.0.0"
    port: int = 7111
    interface: str = "tailscale0"
    refresh_seconds: int = 5


@dataclass(slots=True)
class AirWatchConfig:
    provider: ProviderConfig = field(default_factory=ProviderConfig)
    discord: DiscordConfig = field(default_factory=DiscordConfig)
    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    redis: RedisConfig = field(default_factory=RedisConfig)
    suppression: SuppressionConfig = field(default_factory=SuppressionConfig)
    night_hours: NightHours = field(default_factory=NightHours)
    geofences: list[Geofence] = field(default_factory=list)
    detectors: dict[str, bool] = field(default_factory=dict)
    detector_options: dict[str, dict[str, Any]] = field(default_factory=dict)
    whitelist: list[str] = field(default_factory=list)
    enrichment: dict[str, Any] = field(default_factory=dict)
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    map: MapConfig = field(default_factory=MapConfig)
    notifier: str | None = None

    def detector_enabled(self, name: str, default: bool = True) -> bool:
        return bool(self.detectors.get(name, default))


def _geofences_from_raw(raw: list[dict[str, Any]]) -> list[Geofence]:
    fences: list[Geofence] = []
    for item in raw or []:
        center = item.get("center") or {}
        fences.append(
            Geofence(
                name=item["name"],
                center_lat=item.get("lat", center.get("lat")),
                center_lon=item.get("lon", center.get("lon")),
                radius_miles=item.get("radius_miles"),
                polygon=[tuple(p) for p in item.get("polygon") or []],
            )
        )
    return fences


def load_config(path: str | os.PathLike[str]) -> AirWatchConfig:
    """Load and validate an AirWatch config from a YAML file."""
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    return config_from_dict(raw)


def config_from_dict(raw: dict[str, Any]) -> AirWatchConfig:
    """Build an :class:`AirWatchConfig` from a raw dict (already parsed YAML)."""
    raw = _expand_env(raw)

    prov_raw = raw.get("provider") or {}
    provider = ProviderConfig(
        type=prov_raw.get("type", "mock"),
        poll_interval_seconds=int(prov_raw.get("poll_interval_seconds", 30)),
        options={k: v for k, v in prov_raw.items() if k not in {"type", "poll_interval_seconds"}},
    )

    disc_raw = raw.get("discord") or {}
    discord = DiscordConfig(
        bot_token=_resolve_secret(disc_raw.get("bot_token"), "DISCORD_BOT_TOKEN"),
        channel_id=_resolve_secret(disc_raw.get("channel_id"), "DISCORD_CHANNEL_ID"),
        enabled=bool(disc_raw.get("enabled", True)),
        digest_hour_utc=int(disc_raw.get("digest_hour_utc", 13)),
        command_guild_id=disc_raw.get("command_guild_id") or None,
    )

    db_raw = raw.get("database") or {}
    database = DatabaseConfig(
        dsn=_resolve_secret(db_raw.get("dsn"), "DATABASE_URL"),
        enabled=bool(db_raw.get("enabled", True)),
    )

    redis_raw = raw.get("redis") or {}
    redis = RedisConfig(
        url=_resolve_secret(redis_raw.get("url"), "REDIS_URL") or "redis://localhost:6379/0",
        track_ttl_seconds=int(redis_raw.get("track_ttl_seconds", 24 * 3600)),
    )

    sup_raw = raw.get("suppression") or {}
    suppression = SuppressionConfig(
        same_alert_minutes=int(_minutes(sup_raw.get("same_alert"), 60)),
        same_aircraft_minutes=int(_minutes(sup_raw.get("same_aircraft"), 30)),
    )

    night_raw = raw.get("night_hours") or (raw.get("detector_options", {}) or {}).get("night_activity", {})
    night = NightHours(
        start=_parse_time(night_raw.get("start") if night_raw else None, time(23, 0)),
        end=_parse_time(night_raw.get("end") if night_raw else None, time(5, 0)),
    )

    api_raw = raw.get("api") or {}

    map_raw = raw.get("map") or {}
    map_cfg = MapConfig(
        enabled=bool(map_raw.get("enabled", True)),
        host=str(map_raw.get("host", "0.0.0.0")),
        port=int(map_raw.get("port", 7111)),
        interface=str(map_raw.get("interface", "tailscale0")),
        refresh_seconds=int(map_raw.get("refresh_seconds", 5)),
    )

    return AirWatchConfig(
        provider=provider,
        discord=discord,
        database=database,
        redis=redis,
        suppression=suppression,
        night_hours=night,
        geofences=_geofences_from_raw(raw.get("geofences") or []),
        detectors=dict(raw.get("detectors") or {}),
        detector_options=dict(raw.get("detector_options") or {}),
        whitelist=[str(x).strip().lower() for x in (raw.get("whitelist") or [])],
        enrichment=dict(raw.get("enrichment") or {}),
        api_host=api_raw.get("host", "0.0.0.0"),
        api_port=int(api_raw.get("port", 8000)),
        map=map_cfg,
        notifier=(raw.get("notifier") or None),
    )


def _resolve_secret(value: Any, env_var: str) -> str:
    """Resolve a config secret.

    If the YAML value is the literal ``ENV`` (or empty), fall back to the named
    environment variable. Otherwise use the (already env-expanded) value.
    """
    if value is None or value == "" or value == "ENV":
        return os.environ.get(env_var, "")
    return str(value)


def _minutes(value: Any, default: int) -> int:
    """Parse a duration like ``60m`` / ``30m`` / ``90`` into integer minutes."""
    if value is None:
        return default
    s = str(value).strip().lower()
    if s.endswith("m"):
        return int(s[:-1])
    if s.endswith("h"):
        return int(float(s[:-1]) * 60)
    return int(s)
