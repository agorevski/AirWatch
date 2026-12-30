from __future__ import annotations

import re
from datetime import time

import pytest

from airwatch.config import ConfigError, config_from_dict, load_config


def test_config_from_dict_expands_env_placeholders_and_literal_env(monkeypatch):
    monkeypatch.setenv("ADSBX_API_KEY", "secret-key")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "discord-token")
    monkeypatch.setenv("DISCORD_CHANNEL_ID", "12345")
    monkeypatch.setenv("DATABASE_URL", "postgres://example")
    monkeypatch.setenv("REDIS_URL", "redis://fake/0")

    cfg = config_from_dict(
        {
            "provider": {"type": "adsbexchange", "api_key": "${ADSBX_API_KEY}"},
            "discord": {"bot_token": "ENV", "channel_id": "ENV", "enabled": True},
            "database": {"dsn": "ENV", "enabled": True},
            "redis": {"url": "ENV"},
        }
    )

    assert cfg.provider.options["api_key"] == "secret-key"
    assert cfg.discord.bot_token == "discord-token"
    assert cfg.discord.channel_id == "12345"
    assert cfg.database.dsn == "postgres://example"
    assert cfg.redis.url == "redis://fake/0"


def test_suppression_duration_parsing_to_minutes():
    cfg = config_from_dict({"suppression": {"same_alert": "60m", "same_aircraft": "0.5h"}})
    assert cfg.suppression.same_alert_minutes == 60
    assert cfg.suppression.same_aircraft_minutes == 30


def test_geofence_parsing_for_radius_and_polygon():
    cfg = config_from_dict(
        {
            "geofences": [
                {"name": "Home", "lat": 47.61, "lon": -122.33, "radius_miles": 5},
                {"name": "Box", "polygon": [[0, 0], [0, 1], [1, 1], [1, 0]]},
            ]
        }
    )
    assert cfg.geofences[0].kind == "radius"
    assert cfg.geofences[0].contains(47.61, -122.33)
    assert cfg.geofences[1].kind == "polygon"
    assert cfg.geofences[1].contains(0.5, 0.5)


@pytest.mark.parametrize(
    ("geofences", "message"),
    [
        ({}, "geofences must be a list"),
        (["bad"], r"geofences\[0\] must be a mapping"),
        ([{"lat": 0, "lon": 0, "radius_miles": 1}], r"geofences\[0\]\.name"),
        (
            [{"name": "bad", "lat": 0, "radius_miles": 1}],
            r"geofences\[0\].*center_lon",
        ),
        (
            [{"name": "bad", "polygon": [[0, 0], [1, 1]]}],
            r"geofences\[0\].*at least 3",
        ),
    ],
)
def test_invalid_geofence_config_has_indexed_config_error(geofences, message):
    with pytest.raises(ConfigError, match=message):
        config_from_dict({"geofences": geofences})


def test_night_hours_and_detectors_map_parsing():
    cfg = config_from_dict(
        {
            "night_hours": {"start": "22:30", "end": "06:15"},
            "detectors": {"hover": True, "racetrack": False},
        }
    )
    assert cfg.night_hours.start == time(22, 30)
    assert cfg.night_hours.end == time(6, 15)
    assert cfg.detector_enabled("hover") is True
    assert cfg.detector_enabled("racetrack") is False
    assert cfg.detector_enabled("unknown", default=True) is True


def test_empty_and_null_sections_preserve_core_defaults(tmp_path):
    empty = tmp_path / "empty.yaml"
    empty.write_text("", encoding="utf-8")
    cfg = load_config(empty)
    assert (cfg.api_port, cfg.map.port, cfg.map.refresh_seconds) == (8000, 7111, 5)
    assert cfg.discord.digest_hour_utc == 13

    cfg = config_from_dict(
        {
            "provider": None,
            "discord": None,
            "database": None,
            "redis": None,
            "suppression": None,
            "night_hours": None,
            "api": None,
            "map": None,
            "detectors": None,
            "detector_options": None,
            "enrichment": None,
        }
    )
    assert (cfg.api_port, cfg.map.port, cfg.map.refresh_seconds) == (8000, 7111, 5)


@pytest.mark.parametrize("raw", [[], False, 0, "config"])
def test_non_mapping_root_is_rejected(raw):
    with pytest.raises(ConfigError, match="root must be a mapping"):
        config_from_dict(raw)


def test_non_mapping_section_is_rejected():
    with pytest.raises(ConfigError, match="map must be a mapping"):
        config_from_dict({"map": []})


@pytest.mark.parametrize("section", ["discord", "database", "map"])
@pytest.mark.parametrize(("value", "expected"), [(False, False), ("false", False), (True, True), (" TRUE ", True)])
def test_core_enabled_fields_accept_explicit_booleans(section, value, expected):
    cfg = config_from_dict({section: {"enabled": value}})
    assert getattr(cfg, section).enabled is expected


@pytest.mark.parametrize("section", ["discord", "database", "map"])
@pytest.mark.parametrize("value", ["yes", 1])
def test_core_enabled_fields_reject_ambiguous_values(section, value):
    with pytest.raises(ConfigError, match=rf"{section}\.enabled must be true or false"):
        config_from_dict({section: {"enabled": value}})


@pytest.mark.parametrize(
    ("raw", "field", "expected"),
    [
        ({"api": {"port": 1}}, "api.port", 1),
        ({"api": {"port": 65535}}, "api.port", 65535),
        ({"map": {"port": 1}}, "map.port", 1),
        ({"map": {"port": 65535}}, "map.port", 65535),
        ({"map": {"refresh_seconds": 1}}, "map.refresh_seconds", 1),
        ({"discord": {"digest_hour_utc": 0}}, "discord.digest_hour_utc", 0),
        ({"discord": {"digest_hour_utc": 23}}, "discord.digest_hour_utc", 23),
    ],
)
def test_bounded_core_integers_accept_boundaries(raw, field, expected):
    cfg = config_from_dict(raw)
    values = {
        "api.port": cfg.api_port,
        "map.port": cfg.map.port,
        "map.refresh_seconds": cfg.map.refresh_seconds,
        "discord.digest_hour_utc": cfg.discord.digest_hour_utc,
    }
    assert values[field] == expected


@pytest.mark.parametrize(
    ("raw", "field"),
    [
        ({"api": {"port": 0}}, "api.port"),
        ({"api": {"port": 65536}}, "api.port"),
        ({"map": {"port": 0}}, "map.port"),
        ({"map": {"port": 65536}}, "map.port"),
        ({"map": {"refresh_seconds": 0}}, "map.refresh_seconds"),
        ({"map": {"refresh_seconds": -1}}, "map.refresh_seconds"),
        ({"discord": {"digest_hour_utc": -1}}, "discord.digest_hour_utc"),
        ({"discord": {"digest_hour_utc": 24}}, "discord.digest_hour_utc"),
        ({"discord": {"digest_hour_utc": 1.5}}, "discord.digest_hour_utc"),
        ({"discord": {"digest_hour_utc": True}}, "discord.digest_hour_utc"),
    ],
)
def test_bounded_core_integers_reject_invalid_values(raw, field):
    with pytest.raises(ConfigError, match=rf"{re.escape(field)} must be"):
        config_from_dict(raw)


def test_environment_expanded_integer_and_identifiers_are_normalized(monkeypatch):
    monkeypatch.setenv("MAP_PORT", "7112")
    cfg = config_from_dict(
        {
            "map": {"port": "${MAP_PORT}"},
            "discord": {"channel_id": 123, "command_guild_id": "00456"},
        }
    )
    assert cfg.map.port == 7112
    assert cfg.discord.channel_id == "123"
    assert cfg.discord.command_guild_id == "456"


@pytest.mark.parametrize(("field", "value"), [("channel_id", "abc"), ("command_guild_id", 0)])
def test_invalid_discord_identifiers_fail_during_loading(field, value):
    with pytest.raises(ConfigError, match=rf"discord\.{field} must be a positive decimal identifier"):
        config_from_dict({"discord": {field: value}})


def test_config_error_does_not_echo_invalid_value():
    marker = "SECRET-LIKE-MARKER"
    with pytest.raises(ConfigError) as caught:
        config_from_dict({"map": {"host": marker, "port": marker}})
    assert marker not in str(caught.value)


@pytest.mark.parametrize(
    ("yaml_text", "message"),
    [
        ("whitelist: N911LF", "whitelist must be a list"),
        ("whitelist: [aabbcc, {icao: ddeeff}]", r"whitelist\[1\] must be"),
        ('detectors: {hover: "no"}', r"detectors\.hover must be true or false"),
        ("night_hours: {start: 23:00}", r"night_hours\.start must be a quoted"),
        ("night_hours: {end: '25:00'}", r"night_hours\.end must be between"),
        ("night_hours: {end: dawn}", r"night_hours\.end must be a time"),
        (
            "detector_options: {night_activity: {start: late}}",
            r"detector_options\.night_activity\.start must be a time",
        ),
        ("suppression: {same_alert: soon}", r"suppression\.same_alert must be a duration"),
        ("suppression: {same_aircraft: infh}", r"suppression\.same_aircraft must be a duration"),
        ("redis: {track_ttl_seconds: forever}", r"redis\.track_ttl_seconds must be an integer"),
        ("redis: {track_ttl_seconds: 0}", r"redis\.track_ttl_seconds must be at least 1"),
        ("database: {retention_days: -1}", r"database\.retention_days must be between 0 and 36500"),
    ],
)
def test_bad_yaml_values_raise_config_error_naming_the_field(tmp_path, yaml_text, message):
    path = tmp_path / "config.yaml"
    path.write_text(yaml_text, encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        load_config(path)


def test_accepted_scalar_forms_are_normalized(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        'detectors: {hover: "false", racetrack: "true", long_dwell: }\n'
        "whitelist: [N911LF, 123456]\n"
        "night_hours: {start: 0, end: 05:00}\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.detectors == {"hover": False, "racetrack": True, "long_dwell": False}
    assert cfg.whitelist == ["n911lf", "123456"]
    assert (cfg.night_hours.start, cfg.night_hours.end) == (time(0), time(5))
