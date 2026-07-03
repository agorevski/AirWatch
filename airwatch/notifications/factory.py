"""Notification sink factory."""

from __future__ import annotations

from typing import Any, Literal

from .base import Notifier, NullNotifier
from .console import ConsoleNotifier
from .discord_bot import BotServices, DiscordNotifier
from .suppression import AlertSuppressor

NotifierKind = Literal["console", "discord", "null"]


def build_notifier(
    config: Any,
    suppressor: AlertSuppressor | None = None,
    *,
    kind: NotifierKind | None = None,
    services: BotServices | None = None,
) -> Notifier:
    """Build the configured notifier; console is the local CLI default."""
    discord_config = getattr(config, "discord", config)
    suppressor = suppressor or _suppressor_from_config(config)

    selected = kind or _default_kind(discord_config)
    if selected == "null":
        return NullNotifier()
    if selected == "console":
        return ConsoleNotifier(suppressor=suppressor)
    if selected == "discord":
        return DiscordNotifier(discord_config, suppressor=suppressor, services=services)
    raise ValueError(f"Unknown notifier kind: {selected}")


def _default_kind(discord_config: Any) -> NotifierKind:
    enabled = bool(getattr(discord_config, "enabled", False))
    token = bool(getattr(discord_config, "bot_token", ""))
    return "discord" if enabled and token else "console"


def _suppressor_from_config(config: Any) -> AlertSuppressor | None:
    suppression = getattr(config, "suppression", None)
    if suppression is None:
        return None
    return AlertSuppressor(
        same_alert_minutes=getattr(suppression, "same_alert_minutes", 60),
        same_aircraft_minutes=getattr(suppression, "same_aircraft_minutes", 30),
    )
