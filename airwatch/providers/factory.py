"""Provider factory and registry."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..config import ProviderConfig
from .adsbexchange import AdsbExchangeProvider
from .base import AircraftProvider
from .dump1090 import Dump1090Provider
from .mock import MockProvider
from .resilient import PollSource, ResilientProvider

type ProviderFactory = Callable[[dict[str, Any]], AircraftProvider]

PROVIDERS: dict[str, ProviderFactory] = {
    "adsbexchange": AdsbExchangeProvider,
    "dump1090": Dump1090Provider,
    "mock": MockProvider,
}


def _build_source(name: str, options: dict[str, Any]) -> AircraftProvider:
    provider_type = name.strip().lower()
    try:
        provider_class = PROVIDERS[provider_type]
    except KeyError as exc:
        known = ", ".join(sorted(PROVIDERS))
        raise ValueError(f"Unknown aircraft provider '{name}'. Known providers: {known}") from exc
    return provider_class(options)


def build_provider(cfg: ProviderConfig) -> AircraftProvider:
    """Optionally configure a second endpoint via a nested provider.failover mapping.

    Both live endpoints back off independently. Never forward primary headers
    or credentials to the fallback, even when it uses the same provider type.
    """
    options = dict(cfg.options)
    interval = max(1, cfg.poll_interval_seconds)
    options.setdefault("poll_interval_seconds", interval)
    failover = options.pop("failover", None)
    primary = _build_source(cfg.type, options)
    if isinstance(primary, MockProvider):
        return primary

    cap = float(options.get("max_backoff_seconds", 300))
    fallback = None
    if failover is not None:
        if not isinstance(failover, dict) or not isinstance(failover.get("type"), str):
            raise ValueError("provider.failover must be a mapping with a provider type")
        secondary = dict(failover)
        name = secondary.pop("type")
        if name.strip().lower() == "mock":
            raise ValueError("A live provider cannot fail over to mock data")
        if "max_position_age_seconds" in options:
            secondary.setdefault("max_position_age_seconds", options["max_position_age_seconds"])
        fallback = PollSource(
            _build_source(name, secondary),
            float(secondary.get("poll_interval_seconds", interval)),
            float(secondary.get("max_backoff_seconds", cap)),
        )
    return ResilientProvider(PollSource(primary, interval, cap), fallback)
