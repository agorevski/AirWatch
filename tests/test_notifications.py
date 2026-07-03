from __future__ import annotations

from datetime import UTC, datetime
from io import StringIO

from airwatch.config import config_from_dict
from airwatch.notifications import ConsoleNotifier, DigestScheduler, build_daily_digest, build_notifier
from tests.conftest import make_detection


async def test_console_notifier_sends_and_writes_snapshot(tmp_path, base_time):
    stream = StringIO()
    notifier = ConsoleNotifier(snapshot_dir=tmp_path, stream=stream, use_color=False)
    detection = make_detection("hover", "abc123", "Home", first_seen=base_time)

    assert await notifier.send_detection(detection, b"\x89PNG\r\n") is True
    output = stream.getvalue()
    assert "AirWatch Alert" in output
    assert "Snapshot:" in output
    files = list(tmp_path.glob("*.png"))
    assert len(files) == 1
    assert files[0].read_bytes() == b"\x89PNG\r\n"


def test_build_daily_digest_includes_expected_sections(base_time):
    detections = [
        make_detection("hover", "abc123", "Home", first_seen=base_time),
        make_detection("repeated_passes", "abc123", "Home", first_seen=base_time, metadata={"passes": 4}),
        make_detection("unknown_aircraft", "def456", "Other", first_seen=base_time, metadata={"new_aircraft": True}),
    ]
    digest = build_daily_digest(detections, {"new_aircraft": ["def456"], "active_tracks": 7})
    assert "AirWatch Daily Digest" in digest
    assert "Total detections: **3**" in digest
    assert "Most active aircraft: **ABC123**" in digest
    assert "Longest loiter/hover: **ABC123**" in digest
    assert "Most repeated passes: **ABC123** (4 passes" in digest
    assert "New aircraft observed: DEF456" in digest
    assert "Track Summary" in digest
    assert "Active Tracks: 7" in digest


def test_digest_scheduler_due_logic_with_injected_clock():
    scheduler = DigestScheduler(digest_hour_utc=13, clock=lambda: datetime(2026, 1, 1, 12, tzinfo=UTC))
    assert scheduler.due() is False
    assert scheduler.due(datetime(2026, 1, 1, 13, 1, tzinfo=UTC), None) is True
    assert scheduler.due(
        datetime(2026, 1, 1, 14, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 13, 30, tzinfo=UTC),
    ) is False
    assert scheduler.due(
        datetime(2026, 1, 2, 13, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 13, 30, tzinfo=UTC),
    ) is True


def test_build_notifier_returns_console_when_discord_disabled():
    cfg = config_from_dict({"discord": {"enabled": False}, "suppression": {"same_alert": "1m"}})
    notifier = build_notifier(cfg)
    assert isinstance(notifier, ConsoleNotifier)


def test_import_discord_bot_module_does_not_connect():
    import airwatch.notifications.discord_bot as discord_bot

    assert hasattr(discord_bot, "DiscordNotifier")
