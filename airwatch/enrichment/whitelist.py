"""Runtime whitelist support for known-benign aircraft."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from airwatch.models import Aircraft

if TYPE_CHECKING:
    from airwatch.config import AirWatchConfig


class Whitelist:
    """Case-insensitive whitelist matching ICAO hex IDs or registrations."""

    def __init__(self, identifiers: Iterable[str] = ()) -> None:
        self._identifiers: set[str] = set()
        for identifier in identifiers:
            self.add(identifier)

    @classmethod
    def from_config(cls, cfg: AirWatchConfig) -> Whitelist:
        """Build a whitelist from ``AirWatchConfig.whitelist``."""
        return cls(cfg.whitelist)

    def add(self, identifier: str) -> None:
        """Add an ICAO hex ID or registration to the whitelist."""
        normalized = _normalize_identifier(identifier)
        if normalized:
            self._identifiers.add(normalized)

    def remove(self, identifier: str) -> None:
        """Remove an ICAO hex ID or registration from the whitelist."""
        normalized = _normalize_identifier(identifier)
        if normalized:
            self._identifiers.discard(normalized)

    def is_benign(self, aircraft: Aircraft) -> bool:
        """Return true when the aircraft ICAO or registration is whitelisted."""
        return any(
            identifier in self._identifiers
            for identifier in (
                _normalize_identifier(aircraft.icao),
                _normalize_identifier(aircraft.registration),
            )
        )


def _normalize_identifier(identifier: str | None) -> str:
    return (identifier or "").strip().replace(" ", "").replace("-", "").lower()
