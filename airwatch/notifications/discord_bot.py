"""Discord notification sink and slash-command bot."""

from __future__ import annotations

import asyncio
import io
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from ..config import DiscordConfig
from ..models import Aircraft, Detection
from .base import Notifier
from .suppression import AlertSuppressor

logger = logging.getLogger("airwatch.notifications")

_discord: Any
_app_commands: Any
_commands: Any
try:  # pragma: no cover - exercised when discord.py is installed.
    import discord as _discord
    from discord import app_commands as _app_commands
    from discord.ext import commands as _commands
except ImportError:  # pragma: no cover - keeps imports safe without discord.py.
    _discord = None
    _app_commands = None
    _commands = None

discord: Any = _discord
app_commands: Any = _app_commands
commands: Any = _commands

MaybeAwaitable = Awaitable[Any] | Any


class CommandUnavailable(RuntimeError):
    """Raised when a Discord command has no configured service implementation."""

    def __init__(self, operation: str) -> None:
        super().__init__(f"{operation} is unavailable")
        self.operation = operation


@dataclass(slots=True)
class BotServices:
    """Handles/callables used by Discord slash commands.

    A configured read operation may return ``None`` or an empty collection when
    it has no results. Mutation callbacks may return ``None`` after successful
    completion and must raise when they fail.
    """

    track_store: Any = None
    repository: Any = None
    geofences: Any = None
    watchlist: Any = None
    find_aircraft: Callable[[str], MaybeAwaitable] | None = None
    list_nearby: Callable[[], MaybeAwaitable] | None = None
    list_detections: Callable[[str | None, int], MaybeAwaitable] | None = None
    create_geofence: Callable[[str, float, float, float], MaybeAwaitable] | None = None
    add_watchlist: Callable[[str], MaybeAwaitable] | None = None


class DiscordNotifier(Notifier):
    """Sends alerts to a Discord channel and owns optional slash commands."""

    def __init__(
        self,
        config: DiscordConfig,
        suppressor: AlertSuppressor | None = None,
        *,
        services: BotServices | None = None,
    ) -> None:
        self.config = config
        self.suppressor = suppressor
        self.services = services or BotServices()
        self._bot: Any = None
        self._runner: asyncio.Task[None] | None = None
        self._ready: asyncio.Event | None = None
        self._configured = bool(config.enabled and config.bot_token and discord and commands)

        if config.enabled and config.bot_token and not discord:
            logger.warning("discord.py is not installed; DiscordNotifier is inert")
        if self._configured:
            self._bot = self._build_bot()

    async def start(self) -> None:
        """Start the Discord bot in the background when configured."""
        if not self._configured or not self._bot:
            logger.info("Discord notifier is not configured; skipping bot start")
            return
        if self._runner and not self._runner.done():
            return
        self._ready = asyncio.Event()
        self._runner = asyncio.create_task(self._bot.start(self.config.bot_token))
        self._runner.add_done_callback(_log_runner_failure)
        await asyncio.sleep(0)

    async def close(self) -> None:
        if self._bot and not self._bot.is_closed():
            await self._bot.close()
        if self._runner:
            # wait() does not re-raise: _log_runner_failure already reports errors.
            _, pending = await asyncio.wait({self._runner}, timeout=10)
            if pending:
                self._runner.cancel()
                await asyncio.wait(pending, timeout=1)

    def wants(self, detection: Detection) -> bool:
        if not self._configured or not self.config.channel_id:
            return False
        return self.suppressor is None or not self.suppressor.is_suppressed(detection)

    async def send_detection(self, detection: Detection, image_png: bytes | None = None) -> bool:
        if self.suppressor and not self.suppressor.should_send(detection):
            logger.info("Suppressed alert %s", detection.suppression_key())
            return False

        channel = await self._channel()
        if channel is None:
            logger.warning("Discord channel is unavailable; alert not sent")
            return False

        embed = self._build_embed(detection, bool(image_png))
        file = _discord_file(image_png, "airwatch_detection.png") if image_png else None
        if file:
            await channel.send(embed=embed, file=file)
        else:
            await channel.send(embed=embed)

        if self.suppressor:
            self.suppressor.record(detection)
        return True

    async def send_digest(self, text: str, image_png: bytes | None = None) -> bool:
        channel = await self._channel()
        if channel is None:
            logger.warning("Discord channel is unavailable; digest not sent")
            return False

        file = _discord_file(image_png, "airwatch_digest.png") if image_png else None
        if file:
            await channel.send(content=text, file=file)
        else:
            await channel.send(content=text)
        return True

    def _build_bot(self) -> Any:
        intents = discord.Intents.default()
        bot = commands.Bot(command_prefix="!", intents=intents)

        @bot.event
        async def on_ready() -> None:
            if self._ready and not self._ready.is_set():
                self._ready.set()
            await self._sync_commands(bot)
            logger.info("Discord bot connected as %s", bot.user)

        self._register_commands(bot)
        return bot

    async def _sync_commands(self, bot: Any) -> None:
        try:
            if self.config.command_guild_id:
                guild = discord.Object(id=int(self.config.command_guild_id))
                bot.tree.copy_global_to(guild=guild)
                await bot.tree.sync(guild=guild)
            else:
                await bot.tree.sync()
        except Exception:
            logger.exception("Failed to sync Discord slash commands")

    def _register_commands(self, bot: Any) -> None:
        @bot.tree.command(name="aircraft", description="Look up latest aircraft state")
        async def aircraft(interaction: Any, icao_or_reg: str) -> None:
            await _execute_command(
                interaction,
                "Aircraft lookup",
                lambda: self._lookup_aircraft(icao_or_reg),
                lambda result: _format_object(result, empty="No aircraft found."),
            )

        @bot.tree.command(name="nearby", description="List active aircraft in geofences")
        async def nearby(interaction: Any) -> None:
            await _execute_command(
                interaction,
                "Nearby-aircraft lookup",
                self._nearby,
                lambda result: _format_sequence(
                    result, empty="No active nearby aircraft."
                ),
            )

        @bot.tree.command(name="detections", description="List recent detections")
        async def detections(interaction: Any, type: str | None = None, limit: int = 10) -> None:
            clamped_limit = max(1, min(limit, 25))
            await _execute_command(
                interaction,
                "Detection lookup",
                lambda: self._recent_detections(type, clamped_limit),
                lambda result: _format_sequence(result, empty="No recent detections."),
            )

        geofence = app_commands.Group(name="geofence", description="Manage geofences")

        @geofence.command(name="create", description="Create a radius geofence")
        async def geofence_create(
            interaction: Any,
            name: str,
            latitude: float,
            longitude: float,
            radius_miles: float,
        ) -> None:
            await _execute_command(
                interaction,
                "Geofence creation",
                lambda: self._create_geofence(name, latitude, longitude, radius_miles),
                lambda result: _format_object(
                    result, empty=f"Created geofence {name}."
                ),
            )

        watchlist = app_commands.Group(name="watchlist", description="Manage watchlist")

        @watchlist.command(name="add", description="Add an aircraft identifier to the watchlist")
        async def watchlist_add(interaction: Any, id: str) -> None:
            await _execute_command(
                interaction,
                "Watchlist update",
                lambda: self._add_watchlist(id),
                lambda result: _format_object(result, empty=f"Added {id}."),
            )

        bot.tree.add_command(geofence)
        bot.tree.add_command(watchlist)

    async def _channel(self) -> Any:
        if not self._configured or not self._bot or not self.config.channel_id:
            return None
        channel_id = int(self.config.channel_id)
        channel = self._bot.get_channel(channel_id)
        if channel is not None:
            return channel
        if self._bot.is_ready():
            return await self._bot.fetch_channel(channel_id)
        return None

    def _build_embed(self, detection: Detection, has_image: bool) -> Any:
        emoji = str(detection.metadata.get("emoji") or _emoji_for(detection.detection_type))
        title = detection.title or _humanize(detection.detection_type)
        embed = discord.Embed(
            title=f"{emoji} {title}",
            description=detection.summary or None,
            color=_color_for(detection.confidence),
            timestamp=detection.last_seen,
        )
        embed.add_field(name="Aircraft", value=_aircraft_label(detection), inline=False)
        embed.add_field(name="Type", value=_humanize(detection.detection_type), inline=True)
        embed.add_field(name="Location", value=_location(detection), inline=True)
        embed.add_field(name="Altitude", value=_altitude(detection), inline=True)
        embed.add_field(name="Duration", value=f"{detection.duration_minutes:.1f} min", inline=True)
        embed.add_field(name="Confidence", value=f"{detection.confidence}%", inline=True)
        embed.add_field(name="Geofence", value=detection.geofence_name or "n/a", inline=True)
        if has_image:
            embed.set_image(url="attachment://airwatch_detection.png")
        return embed

    async def _lookup_aircraft(self, query: str) -> Any:
        if self.services.find_aircraft:
            return await _maybe_await(self.services.find_aircraft(query))
        return await _invoke_first(
            (self.services.track_store, self.services.repository),
            ("find_aircraft", "get_aircraft", "get_latest", "lookup"),
            "Aircraft lookup",
            query,
        )

    async def _nearby(self) -> Any:
        if self.services.list_nearby:
            return await _maybe_await(self.services.list_nearby())
        return await _invoke_first(
            (self.services.geofences, self.services.track_store, self.services.repository),
            ("list_nearby", "nearby", "active_aircraft", "list_active"),
            "Nearby-aircraft lookup",
        )

    async def _recent_detections(self, detection_type: str | None, limit: int) -> Any:
        if self.services.list_detections:
            return await _maybe_await(self.services.list_detections(detection_type, limit))
        return await _invoke_first(
            (self.services.repository,),
            ("list_detections", "recent_detections", "get_recent_detections"),
            "Detection lookup",
            detection_type,
            limit,
        )

    async def _create_geofence(
        self,
        name: str,
        latitude: float,
        longitude: float,
        radius_miles: float,
    ) -> Any:
        if self.services.create_geofence:
            return await _maybe_await(
                self.services.create_geofence(name, latitude, longitude, radius_miles)
            )
        return await _invoke_first(
            (self.services.geofences, self.services.repository),
            ("create_geofence", "create_radius", "add_radius"),
            "Geofence creation",
            name,
            latitude,
            longitude,
            radius_miles,
        )

    async def _add_watchlist(self, aircraft_id: str) -> Any:
        if self.services.add_watchlist:
            return await _maybe_await(self.services.add_watchlist(aircraft_id))
        return await _invoke_first(
            (self.services.watchlist, self.services.repository),
            ("add_watchlist", "add", "watchlist_add"),
            "Watchlist update",
            aircraft_id,
        )


def _log_runner_failure(runner: asyncio.Task[None]) -> None:
    if runner.cancelled():
        return
    error = runner.exception()
    if error is not None:
        logger.error("Discord bot stopped with an error", exc_info=error)


async def _maybe_await(value: MaybeAwaitable) -> Any:
    if hasattr(value, "__await__"):
        return await value
    return value


async def _invoke_first(
    handles: Sequence[Any],
    method_names: Sequence[str],
    operation: str,
    *args: Any,
) -> Any:
    for handle in handles:
        if handle is None:
            continue
        for method_name in method_names:
            method = getattr(handle, method_name, None)
            if callable(method):
                return await _maybe_await(method(*args))
    raise CommandUnavailable(operation)


async def _execute_command(
    interaction: Any,
    operation: str,
    invoke: Callable[[], MaybeAwaitable],
    format_result: Callable[[Any], str],
) -> None:
    await interaction.response.defer()
    try:
        result = await _maybe_await(invoke())
    except CommandUnavailable:
        await _reply(interaction, f"{operation} is unavailable in this configuration.")
        return
    await _reply(interaction, format_result(result))


async def _reply(interaction: Any, content: str) -> None:
    content = content[:1900]
    if interaction.response.is_done():
        await interaction.followup.send(content)
    else:
        await interaction.response.send_message(content)


def _discord_file(image_png: bytes | None, filename: str) -> Any:
    if image_png is None:
        return None
    return discord.File(io.BytesIO(image_png), filename=filename)


def _format_sequence(value: Any, *, empty: str) -> str:
    if not value:
        return empty
    if isinstance(value, str):
        return value
    try:
        items = list(value)
    except TypeError:
        return _format_object(value, empty=empty)
    if not items:
        return empty
    return "\n".join(f"- {_format_object(item, empty='')}" for item in items[:25])


def _format_object(value: Any, *, empty: str) -> str:
    if value is None:
        return empty
    if isinstance(value, str):
        return value
    if isinstance(value, Detection):
        return (
            f"{value.icao.upper()} {_humanize(value.detection_type)} "
            f"{value.confidence}% at {value.geofence_name or 'n/a'}"
        )
    if isinstance(value, Aircraft):
        return _format_mapping(value.to_dict())
    if hasattr(value, "to_dict"):
        return _format_mapping(value.to_dict())
    if isinstance(value, dict):
        return _format_mapping(value)
    return str(value)


def _format_mapping(value: dict[str, Any]) -> str:
    wanted = (
        "icao",
        "callsign",
        "registration",
        "latitude",
        "longitude",
        "altitude_ft",
        "geofence_name",
        "detection_type",
        "confidence",
    )
    parts = [f"{key}={value[key]}" for key in wanted if value.get(key) is not None]
    return ", ".join(parts) if parts else str(value)


def _emoji_for(detection_type: str) -> str:
    mapping = {
        "long_dwell": "🛰️",
        "hover": "🛑",
        "night_activity": "🌙",
        "repeated_passes": "🔁",
        "watchlist": "👀",
    }
    return mapping.get(detection_type, "✈️")


def _humanize(value: str) -> str:
    return value.replace("_", " ").replace("-", " ").title() if value else "Detection"


def _aircraft_label(detection: Detection) -> str:
    parts = [detection.icao.upper()]
    if detection.callsign:
        parts.append(f"callsign {detection.callsign}")
    if detection.registration:
        parts.append(f"reg {detection.registration}")
    return " / ".join(parts)


def _location(detection: Detection) -> str:
    if detection.latitude is None or detection.longitude is None:
        return "n/a"
    return f"{detection.latitude:.5f}, {detection.longitude:.5f}"


def _altitude(detection: Detection) -> str:
    return "n/a" if detection.altitude_ft is None else f"{detection.altitude_ft:,} ft"


def _color_for(confidence: int) -> int:
    if confidence >= 80:
        return 0xE74C3C
    if confidence >= 50:
        return 0xF1C40F
    return 0x3498DB
