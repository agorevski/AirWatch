"""Notification sinks and helpers."""

from __future__ import annotations

from .base import Notifier, NullNotifier
from .console import ConsoleNotifier
from .digest import DigestScheduler, build_daily_digest
from .discord_bot import BotServices, DiscordNotifier
from .factory import build_notifier
from .suppression import AlertSuppressor

__all__ = [
    "AlertSuppressor",
    "BotServices",
    "ConsoleNotifier",
    "DigestScheduler",
    "DiscordNotifier",
    "Notifier",
    "NullNotifier",
    "build_daily_digest",
    "build_notifier",
]
