"""Prioritized polling without sleeps or retries inside the engine cycle."""

from __future__ import annotations

import logging
import math
from contextlib import AsyncExitStack
from dataclasses import dataclass
from time import monotonic

from ..models import Aircraft
from .base import AircraftProvider

logger = logging.getLogger(__name__)


class ProviderBackoffError(RuntimeError):
    """No source is due for a poll yet."""


@dataclass
class PollSource:
    provider: AircraftProvider
    interval: float
    max_backoff: float
    due: float = 0
    backoff: float = 0

    def __post_init__(self) -> None:
        if not math.isfinite(self.interval) or self.interval < 1:
            raise ValueError("poll_interval_seconds must be at least one second")
        if not math.isfinite(self.max_backoff) or self.max_backoff <= 0:
            raise ValueError("max_backoff_seconds must be finite and positive")
        self.max_backoff = max(self.interval, self.max_backoff)


class ResilientProvider(AircraftProvider):
    """Try the primary first when due. Empty snapshots count as successes."""

    def __init__(self, primary: PollSource, fallback: PollSource | None = None) -> None:
        self.sources = [primary]
        if fallback is not None:
            self.sources.append(fallback)
        self.name = primary.provider.name
        self.active_source: str | None = None

    @property
    def retry_after_seconds(self) -> float:
        primary = self.sources[0]
        due = min(source.due for source in self.sources) if primary.backoff else primary.due
        return max(0.0, due - monotonic())

    async def get_aircraft(self) -> list[Aircraft]:
        last_error = None
        for source in self.sources:
            start = monotonic()
            if start < source.due:
                if not source.backoff:
                    break
                continue
            source.due = start + source.interval
            try:
                aircraft = await source.provider.get_aircraft()
            except Exception as exc:
                source.backoff = min(source.max_backoff, 2 * (source.backoff or source.interval))
                source.due = monotonic() + source.backoff
                logger.warning(
                    "%s failed (%s); backing off for %.1fs",
                    source.provider.name,
                    type(exc).__name__,
                    source.backoff,
                )
                last_error = exc
                continue
            source.backoff = 0
            self.active_source = source.provider.name
            return aircraft
        self.active_source = None
        if last_error is not None:
            raise last_error
        raise ProviderBackoffError(f"Next provider poll in {self.retry_after_seconds:.1f}s")

    async def close(self) -> None:
        async with AsyncExitStack() as stack:
            for source in self.sources:
                stack.push_async_callback(source.provider.close)
