from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from airwatch.config import config_from_dict
from airwatch.notifications import (
    AlertSuppressor,
    BotServices,
    CommandUnavailable,
    ConsoleNotifier,
    DigestScheduler,
    DiscordNotifier,
    build_daily_digest,
    build_notifier,
)
from airwatch.notifications.digest import MAX_DIGEST_CHARS
from airwatch.notifications.discord_bot import _execute_command, _invoke_first, _reply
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
    assert "New aircraft observed: **1** (DEF456)" in digest
    assert "Track Summary" in digest
    assert "Active Tracks: 7" in digest


def test_daily_digest_uses_only_valid_repeated_pass_evidence(base_time):
    detections = [
        make_detection("hover", "wrong", "Home", first_seen=base_time, metadata={"count": 999}),
        make_detection(
            "repeated_passes",
            "right",
            "Home",
            first_seen=base_time,
            metadata={"passes": 3, "count": 9},
        ),
        make_detection(
            "repeated_passes",
            "right",
            "Home",
            first_seen=base_time,
            metadata={"passes": 5},
        ),
    ]
    digest = build_daily_digest(detections)
    assert "Most repeated passes: **RIGHT** (5 passes" in digest
    assert "999 passes" not in digest
    assert "8 passes" not in digest


@pytest.mark.parametrize("invalid", [True, 3.5, 0, -2, "3.5", float("inf"), {"count": 3}])
def test_daily_digest_reports_unavailable_for_invalid_pass_counts(base_time, invalid):
    digest = build_daily_digest(
        [
            make_detection(
                "repeated_passes",
                "abc123",
                "Home",
                first_seen=base_time,
                metadata={"passes": invalid},
            )
        ]
    )
    assert "Most repeated passes: count unavailable" in digest


def test_daily_digest_pass_alias_fallback_and_absence_rendering(base_time):
    fallback = build_daily_digest(
        [
            make_detection(
                "repeated_passes",
                "abc123",
                "Home",
                first_seen=base_time,
                metadata={"passes": False, "pass_count": 2},
            )
        ]
    )
    assert "(2 passes" in fallback

    stripped = build_daily_digest(
        [
            make_detection(
                "repeated_passes",
                "abc123",
                "Home",
                first_seen=base_time,
                metadata={"passes": " 4 "},
            )
        ]
    )
    assert "(4 passes" in stripped
    assert "Most repeated passes: none" in build_daily_digest([])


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


def _fake_interaction() -> SimpleNamespace:
    response = SimpleNamespace(defer=AsyncMock(), is_done=lambda: True)
    return SimpleNamespace(response=response, followup=SimpleNamespace(send=AsyncMock()))


@pytest.mark.asyncio
async def test_invoke_first_distinguishes_unavailable_from_successful_none():
    with pytest.raises(CommandUnavailable, match="Aircraft lookup"):
        await _invoke_first((None, object()), ("find",), "Aircraft lookup", "abc123")

    service = SimpleNamespace(find=lambda query: None)
    assert await _invoke_first((service,), ("find",), "Aircraft lookup", "abc123") is None


@pytest.mark.asyncio
async def test_explicit_sync_and_async_callbacks_override_fallback_handles():
    fallback = SimpleNamespace(find_aircraft=Mock(return_value="fallback"))
    sync_callback = Mock(return_value="sync")
    notifier = DiscordNotifier(
        config_from_dict({"discord": {"enabled": False}}).discord,
        services=BotServices(track_store=fallback, find_aircraft=sync_callback),
    )
    assert await notifier._lookup_aircraft("abc123") == "sync"
    sync_callback.assert_called_once_with("abc123")
    fallback.find_aircraft.assert_not_called()

    async_callback = AsyncMock(return_value="async")
    notifier.services.find_aircraft = async_callback
    assert await notifier._lookup_aircraft("def456") == "async"
    async_callback.assert_awaited_once_with("def456")
    fallback.find_aircraft.assert_not_called()


@pytest.mark.asyncio
async def test_invoke_first_propagates_first_matching_method_failure():
    first = SimpleNamespace(find=Mock(side_effect=RuntimeError("backend failed")))
    later = SimpleNamespace(find=Mock(return_value="should not run"))

    with pytest.raises(RuntimeError, match="backend failed"):
        await _invoke_first((first, later), ("find",), "Aircraft lookup", "abc123")

    later.find.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operation", "invoke", "forbidden"),
    [
        (
            "Geofence creation",
            lambda notifier: notifier._create_geofence("Home", 1.0, 2.0, 3.0),
            "Created",
        ),
        (
            "Watchlist update",
            lambda notifier: notifier._add_watchlist("abc123"),
            "Added",
        ),
    ],
)
async def test_unsupported_mutations_never_look_successful(operation, invoke, forbidden):
    notifier = DiscordNotifier(config_from_dict({"discord": {"enabled": False}}).discord)
    interaction = _fake_interaction()

    await _execute_command(
        interaction,
        operation,
        lambda: invoke(notifier),
        lambda result: forbidden,
    )

    interaction.response.defer.assert_awaited_once_with()
    interaction.followup.send.assert_awaited_once()
    message = interaction.followup.send.await_args.args[0]
    assert "unavailable" in message
    assert forbidden not in message


@pytest.mark.asyncio
async def test_supported_empty_results_remain_distinct_from_unavailable():
    notifier = DiscordNotifier(
        config_from_dict({"discord": {"enabled": False}}).discord,
        services=BotServices(
            find_aircraft=lambda query: None,
            list_detections=lambda detection_type, limit: [],
            create_geofence=lambda name, lat, lon, radius: None,
        ),
    )

    assert await notifier._lookup_aircraft("abc123") is None
    assert await notifier._recent_detections(None, 10) == []
    assert await notifier._create_geofence("Home", 1.0, 2.0, 3.0) is None

    aircraft = _fake_interaction()
    await _execute_command(
        aircraft,
        "Aircraft lookup",
        lambda: notifier._lookup_aircraft("abc123"),
        lambda result: "No aircraft found." if result is None else str(result),
    )
    aircraft.followup.send.assert_awaited_once_with("No aircraft found.")

    detections = _fake_interaction()
    await _execute_command(
        detections,
        "Detection lookup",
        lambda: notifier._recent_detections(None, 10),
        lambda result: "No recent detections." if not result else str(result),
    )
    detections.followup.send.assert_awaited_once_with("No recent detections.")

    mutation = _fake_interaction()
    await _execute_command(
        mutation,
        "Geofence creation",
        lambda: notifier._create_geofence("Home", 1.0, 2.0, 3.0),
        lambda result: "Created geofence Home." if result is None else str(result),
    )
    mutation.followup.send.assert_awaited_once_with("Created geofence Home.")


@pytest.mark.asyncio
async def test_command_defers_before_service_and_uses_one_followup():
    interaction = _fake_interaction()

    async def delayed_operation():
        interaction.response.defer.assert_awaited_once_with()
        return "complete"

    await _execute_command(interaction, "Lookup", delayed_operation, str)

    interaction.followup.send.assert_awaited_once_with("complete")


@pytest.mark.asyncio
async def test_reply_truncates_followup_to_1900_characters():
    interaction = _fake_interaction()
    await _reply(interaction, "x" * 2000)
    interaction.followup.send.assert_awaited_once_with("x" * 1900)


def test_digest_with_many_new_aircraft_shows_count_and_sample():
    digest = build_daily_digest([], {"new_aircraft": [f"a{i:05x}" for i in range(230)]})
    assert "New aircraft observed: **230** (A00000, " in digest
    assert "+220 more)" in digest
    assert "A000E5" not in digest


def test_digest_stays_within_discord_limit_with_oversized_names(base_time):
    digest = build_daily_digest([make_detection("hover", "abc123", "x" * 5000, first_seen=base_time)])
    assert len(digest) == MAX_DIGEST_CHARS < 2000


def _configured_discord(suppressor=None):
    config = config_from_dict(
        {"discord": {"enabled": True, "bot_token": "token", "channel_id": "123"}}
    )
    return DiscordNotifier(config.discord, suppressor=suppressor)


@pytest.mark.parametrize(
    "build",
    [lambda suppressor: ConsoleNotifier(suppressor, stream=StringIO()), _configured_discord],
)
def test_wants_follows_suppressor_without_changing_it(build):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    suppressor = AlertSuppressor(60, 30, clock=lambda: now)
    notifier = build(suppressor)
    detection = make_detection()

    assert notifier.wants(detection) is notifier.wants(detection) is True
    suppressor.record(detection)
    assert notifier.wants(detection) is False

    now += timedelta(hours=2)
    before = dict(suppressor._by_key), dict(suppressor._by_icao)
    assert notifier.wants(detection) is True
    assert (suppressor._by_key, suppressor._by_icao) == before
    assert build(None).wants(detection) is True


def test_unconfigured_discord_does_not_want_images():
    notifier = DiscordNotifier(config_from_dict({"discord": {"enabled": False}}).discord)
    assert notifier.wants(make_detection()) is False


async def test_discord_runner_failure_is_logged_once_before_close(caplog):
    notifier = _configured_discord()
    notifier._bot = Mock(
        start=AsyncMock(side_effect=RuntimeError("bad token")),
        is_closed=Mock(return_value=False),
        close=AsyncMock(),
    )
    await notifier.start()
    await asyncio.sleep(0)
    assert caplog.text.count("Discord bot stopped with an error") == 1
    assert "bad token" in caplog.text

    await notifier.close()
    assert len([r for r in caplog.records if r.levelname == "ERROR"]) == 1


async def test_discord_runner_cancellation_is_silent_and_does_not_escape_close(caplog):
    notifier = _configured_discord()
    notifier._bot = Mock(
        start=lambda token: asyncio.Event().wait(),
        is_closed=Mock(return_value=True),
    )
    await notifier.start()
    notifier._runner.cancel()
    await notifier.close()
    assert notifier._runner.cancelled()
    assert not [r for r in caplog.records if r.levelname == "ERROR"]
