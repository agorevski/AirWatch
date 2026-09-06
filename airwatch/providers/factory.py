"""Provider factory and registry."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..config import ProviderConfig
from .adsbexchange import AdsbExchangeProvider
from .base import AircraftProvider
from .dump1090 import Dump1090Provider
from .mock import MockProvider

type ProviderFactory = Callable[[dict[str, Any]], AircraftProvider]

PROVIDERS: dict[str, ProviderFactory] = {
    "adsbexchange": AdsbExchangeProvider,
    "dump1090": Dump1090Provider,
    "mock": MockProvider,
}


def build_provider(cfg: ProviderConfig) -> AircraftProvider:
    """Build a provider from configuration."""
    provider_type = cfg.type.strip().lower()
    try:
        provider_class = PROVIDERS[provider_type]
    except KeyError as exc:
        known = ", ".join(sorted(PROVIDERS))
        raise ValueError(f"Unknown aircraft provider '{cfg.type}'. Known providers: {known}") from exc
    options = dict(cfg.options)
    options.setdefault("poll_interval_seconds", cfg.poll_interval_seconds)
    return provider_class(options)
