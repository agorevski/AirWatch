"""Configuration loading for AirWatch.

Loads a YAML config file, expands ``ENV`` / ``${VAR}`` references from the
environment, and exposes typed accessor objects. Designed so that secrets
(Discord token, DB password) live only in environment variables.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import time
from typing import Any

import yaml

from .geo import Geofence

_ENV_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)\}")
_INTEGER_PATTERN = re.compile(r"[+-]?\d+")
_TIME_PATTERN = re.compile(r"(\d{1,2})(?::(\d{1,2})(?::00)?)?")


class ConfigError(ValueError):
    """Raised when configuration has an invalid shape or core value."""


def _mapping(value: Any, field_name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ConfigError(f"{field_name} must be a mapping")
    return dict(value)


def _boolean(value: Any, field_name: str, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized == "true":
            return True
        if normalized == "false":
            return False
    raise ConfigError(f"{field_name} must be true or false")


def _bounded_integer(
    value: Any, field_name: str, default: int, minimum: int, maximum: int | None = None
) -> int:
    if value is None:
        result = default
    elif isinstance(value, bool):
        raise ConfigError(f"{field_name} must be an integer")
    elif isinstance(value, int):
        result = value
    elif isinstance(value, str) and _INTEGER_PATTERN.fullmatch(value.strip()):
        result = int(value.strip())
    else:
        raise ConfigError(f"{field_name} must be an integer")

    requirement = f"at least {minimum}" if maximum is None else f"between {minimum} and {maximum}"
    if result < minimum or (maximum is not None and result > maximum):
        raise ConfigError(f"{field_name} must be {requirement}")
    return result


def _nonblank_string(value: Any, field_name: str, default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{field_name} must be a nonblank string")
    return value


def _optional_identifier(value: Any, field_name: str) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ConfigError(f"{field_name} must be a positive decimal identifier")
    if isinstance(value, int):
        if value > 0:
            return str(value)
    elif isinstance(value, str):
        normalized = value.strip()
        if normalized.isdecimal() and int(normalized) > 0:
            return str(int(normalized))
    raise ConfigError(f"{field_name} must be a positive decimal identifier")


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


def _parse_time(value: Any, field_name: str, default: time) -> time:
    if value is None or value == "":
        return default
    if isinstance(value, int) and not isinstance(value, bool) and value >= 60:
        # YAML 1.1 reads an unquoted 23:00 as the base-60 integer 1380.
        raise ConfigError(f'{field_name} must be a quoted "HH:MM" time, for example "23:00"')
    match = None if isinstance(value, bool) else _TIME_PATTERN.fullmatch(str(value).strip())
    if match is None:
        raise ConfigError(f'{field_name} must be a time in "HH:MM" format')
    try:
        return time(hour=int(match[1]), minute=int(match[2] or 0))
    except ValueError as error:
        raise ConfigError(f"{field_name} must be between 00:00 and 23:59") from error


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
    #: Delete rows older than this many days; 0 keeps everything.
    retention_days: int = 0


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


def _geofences_from_raw(raw: Any) -> list[Geofence]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ConfigError("geofences must be a list")

    fences: list[Geofence] = []
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise ConfigError(f"geofences[{index}] must be a mapping")
        if "name" not in item:
            raise ConfigError(f"geofences[{index}].name is required")
        center = _mapping(item.get("center"), f"geofences[{index}].center")
        polygon = item.get("polygon") or []
        if not isinstance(polygon, list):
            raise ConfigError(f"geofences[{index}].polygon must be a list")
        try:
            fences.append(
                Geofence(
                    name=str(item["name"]),
                    center_lat=item.get("lat", center.get("lat")),
                    center_lon=item.get("lon", center.get("lon")),
                    radius_miles=item.get("radius_miles"),
                    polygon=[
                        tuple(vertex) if isinstance(vertex, (list, tuple)) else vertex
                        for vertex in polygon
                    ],
                )
            )
        except (TypeError, ValueError) as error:
            raise ConfigError(f"geofences[{index}]: {error}") from error
    return fences


def _whitelist_from_raw(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ConfigError("whitelist must be a list")
    for index, item in enumerate(raw):
        # All-digit ICAO addresses may arrive as YAML integers.
        if isinstance(item, bool) or not isinstance(item, (str, int)):
            raise ConfigError(f"whitelist[{index}] must be an ICAO hex ID or registration")
    return [str(item).strip().lower() for item in raw]


def load_config(path: str | os.PathLike[str]) -> AirWatchConfig:
    """Load and validate an AirWatch config from a YAML file."""
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if raw is None:
        raw = {}
    return config_from_dict(raw)


def config_from_dict(raw: dict[str, Any]) -> AirWatchConfig:
    """Build an :class:`AirWatchConfig` from a raw dict (already parsed YAML)."""
    raw = _mapping(raw, "root")
    raw = _expand_env(raw)

    prov_raw = _mapping(raw.get("provider"), "provider")
    provider = ProviderConfig(
        type=_nonblank_string(prov_raw.get("type"), "provider.type", "mock").strip().lower(),
        poll_interval_seconds=_bounded_integer(
            prov_raw.get("poll_interval_seconds"), "provider.poll_interval_seconds", 30, 1
        ),
        options={k: v for k, v in prov_raw.items() if k not in {"type", "poll_interval_seconds"}},
    )

    disc_raw = _mapping(raw.get("discord"), "discord")
    channel_id = _resolve_secret(disc_raw.get("channel_id"), "DISCORD_CHANNEL_ID")
    discord = DiscordConfig(
        bot_token=_resolve_secret(disc_raw.get("bot_token"), "DISCORD_BOT_TOKEN"),
        channel_id=_optional_identifier(channel_id, "discord.channel_id") or "",
        enabled=_boolean(disc_raw.get("enabled"), "discord.enabled", True),
        digest_hour_utc=_bounded_integer(
            disc_raw.get("digest_hour_utc"), "discord.digest_hour_utc", 13, 0, 23
        ),
        command_guild_id=_optional_identifier(
            disc_raw.get("command_guild_id"), "discord.command_guild_id"
        ),
    )

    db_raw = _mapping(raw.get("database"), "database")
    database = DatabaseConfig(
        dsn=_resolve_secret(db_raw.get("dsn"), "DATABASE_URL"),
        enabled=_boolean(db_raw.get("enabled"), "database.enabled", True),
        retention_days=_bounded_integer(
            db_raw.get("retention_days"), "database.retention_days", 0, 0, 36500
        ),
    )

    redis_raw = _mapping(raw.get("redis"), "redis")
    redis = RedisConfig(
        url=_resolve_secret(redis_raw.get("url"), "REDIS_URL") or "redis://localhost:6379/0",
        track_ttl_seconds=_bounded_integer(
            redis_raw.get("track_ttl_seconds"), "redis.track_ttl_seconds", 24 * 3600, 1
        ),
    )

    sup_raw = _mapping(raw.get("suppression"), "suppression")
    suppression = SuppressionConfig(
        same_alert_minutes=_minutes(sup_raw.get("same_alert"), "suppression.same_alert", 60),
        same_aircraft_minutes=_minutes(
            sup_raw.get("same_aircraft"), "suppression.same_aircraft", 30
        ),
    )

    detector_options = _mapping(raw.get("detector_options"), "detector_options")
    night_field = "night_hours"
    night_raw = _mapping(raw.get(night_field), night_field)
    if not night_raw:
        night_field = "detector_options.night_activity"
        night_raw = _mapping(detector_options.get("night_activity"), night_field)
    night = NightHours(
        start=_parse_time(night_raw.get("start"), f"{night_field}.start", time(23, 0)),
        end=_parse_time(night_raw.get("end"), f"{night_field}.end", time(5, 0)),
    )

    api_raw = _mapping(raw.get("api"), "api")

    map_raw = _mapping(raw.get("map"), "map")
    map_cfg = MapConfig(
        enabled=_boolean(map_raw.get("enabled"), "map.enabled", True),
        host=_nonblank_string(map_raw.get("host"), "map.host", "0.0.0.0"),
        port=_bounded_integer(map_raw.get("port"), "map.port", 7111, 1, 65535),
        interface=_nonblank_string(map_raw.get("interface"), "map.interface", "tailscale0"),
        refresh_seconds=_bounded_integer(
            map_raw.get("refresh_seconds"), "map.refresh_seconds", 5, 1
        ),
    )
    detectors = {
        name: _boolean(value, f"detectors.{name}", False)
        for name, value in _mapping(raw.get("detectors"), "detectors").items()
    }
    enrichment = _mapping(raw.get("enrichment"), "enrichment")

    return AirWatchConfig(
        provider=provider,
        discord=discord,
        database=database,
        redis=redis,
        suppression=suppression,
        night_hours=night,
        geofences=_geofences_from_raw(raw.get("geofences")),
        detectors=detectors,
        detector_options=detector_options,
        whitelist=_whitelist_from_raw(raw.get("whitelist")),
        enrichment=enrichment,
        api_host=_nonblank_string(api_raw.get("host"), "api.host", "0.0.0.0"),
        api_port=_bounded_integer(api_raw.get("port"), "api.port", 8000, 1, 65535),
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


def _minutes(value: Any, field_name: str, default: int) -> int:
    """Parse a duration like ``60m`` / ``1.5h`` / ``90`` into integer minutes."""
    if value is None:
        return default
    s = str(value).strip().lower()
    try:
        if s.endswith("m"):
            return int(s[:-1])
        if s.endswith("h"):
            return int(float(s[:-1]) * 60)
        return int(s)
    except (ValueError, OverflowError) as error:
        raise ConfigError(
            f"{field_name} must be a duration in minutes or hours, for example 90, 90m or 1.5h"
        ) from error
