from __future__ import annotations

from datetime import time

from airwatch.config import config_from_dict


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
