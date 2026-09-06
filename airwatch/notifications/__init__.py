"""Notification sinks and helpers."""

from __future__ import annotations

from .base import Notifier, NullNotifier
from .console import ConsoleNotifier
from .digest import DigestScheduler, build_daily_digest
from .discord_bot import BotServices, CommandUnavailable, DiscordNotifier
from .factory import build_notifier
from .suppression import AlertSuppressor

__all__ = [
    "AlertSuppressor",
    "BotServices",
    "ConsoleNotifier",
    "CommandUnavailable",
    "DigestScheduler",
    "DiscordNotifier",
    "Notifier",
    "NullNotifier",
    "build_daily_digest",
    "build_notifier",
]
