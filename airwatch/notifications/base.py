"""Notification engine interface.

A Notifier accepts :class:`~airwatch.models.Detection` objects (optionally with
a rendered map image) and delivers them to a sink (Discord, log, etc.). The
engine depends only on this interface so notifications can be tested without a
live Discord connection.
"""

from __future__ import annotations

import abc

from ..models import Detection


class Notifier(abc.ABC):
    """Delivers detection alerts to an output channel."""

    @abc.abstractmethod
    async def send_detection(self, detection: Detection, image_png: bytes | None = None) -> bool:
        """Deliver an alert. Returns True if actually sent (not suppressed)."""

    async def send_digest(self, text: str, image_png: bytes | None = None) -> bool:
        """Deliver a daily digest message. Default no-op returns False."""
        return False

    async def close(self) -> None:
        return None


class NullNotifier(Notifier):
    """A notifier that drops everything. Useful for tests / disabled Discord."""

    def __init__(self) -> None:
        self.sent: list[Detection] = []

    async def send_detection(self, detection: Detection, image_png: bytes | None = None) -> bool:
        self.sent.append(detection)
        return True
