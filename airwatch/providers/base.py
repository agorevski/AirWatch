"""Provider plugin interface.

A provider is the data source: it returns the current set of aircraft state
vectors. Implementations live alongside this module (adsbexchange, dump1090,
mock) and are constructed via :func:`airwatch.providers.factory.build_provider`.
"""

from __future__ import annotations

import abc

from ..models import Aircraft


class ProviderPayloadError(ValueError):
    """Raised when a provider response lacks a valid aircraft collection."""


class AircraftProvider(abc.ABC):
    """Abstract base class for all ADS-B providers."""

    #: short identifier set on each Aircraft.source
    name: str = "base"

    @abc.abstractmethod
    async def get_aircraft(self) -> list[Aircraft]:
        """Return the current snapshot of observed aircraft.

        A valid empty aircraft array returns an empty list. Transport failures
        and invalid response envelopes raise so the engine can log and continue
        on its next cycle; invalid individual rows may still be skipped.
        """
        raise NotImplementedError

    async def close(self) -> None:
        """Release any held resources (HTTP sessions, etc.). Optional."""
        return None

    async def __aenter__(self) -> AircraftProvider:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()
