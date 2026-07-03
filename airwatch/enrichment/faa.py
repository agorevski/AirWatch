"""FAA registry enrichment from a local releasable aircraft CSV."""

from __future__ import annotations

import csv
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger("airwatch.enrichment")

_REGISTRATION_ALIASES = ("registration", "n_number", "nnumber", "tail", "tail_number")
_ICAO_ALIASES = ("icao", "icao24", "hex", "mode_s_code_hex", "mode_s_hex")
_OWNER_ALIASES = ("owner", "name", "registrant", "registered_owner")
_TYPE_ALIASES = ("type", "aircraft_type", "type_aircraft", "typecode", "mfr_mdl_code", "model")


class FaaRegistry:
    """Lazy local FAA CSV index keyed by registration and ICAO hex."""

    def __init__(self, csv_path: str | Path | None = None, *, enabled: bool = True) -> None:
        self.csv_path = Path(csv_path).expanduser() if csv_path else None
        self.enabled = enabled
        self._loaded = False
        self._by_registration: dict[str, dict[str, str]] = {}
        self._by_icao: dict[str, dict[str, str]] = {}

    async def lookup(self, registration: str | None) -> dict[str, str] | None:
        """Return FAA data for a registration, or ``None`` when unavailable."""
        if not self.enabled or not registration:
            return None
        self._load()
        for candidate in _registration_candidates(registration):
            if record := self._by_registration.get(candidate):
                return dict(record)
        return None

    async def lookup_icao(self, icao: str | None) -> dict[str, str] | None:
        """Return FAA data for an ICAO hex ID, or ``None`` when unavailable."""
        if not self.enabled or not icao:
            return None
        self._load()
        normalized = _normalize_icao(icao)
        if not normalized:
            return None
        if record := self._by_icao.get(normalized):
            return dict(record)
        return None

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if not self.csv_path:
            return
        try:
            with self.csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    try:
                        self._index_row(row)
                    except Exception as exc:
                        logger.debug("Skipping malformed FAA registry row: %s", exc, exc_info=True)
        except Exception as exc:
            logger.debug("Failed to load FAA registry CSV %s: %s", self.csv_path, exc, exc_info=True)
            self._by_registration.clear()
            self._by_icao.clear()

    def _index_row(self, row: dict[str, Any]) -> None:
        normalized_row = {_normalize_key(k): str(v).strip() for k, v in row.items() if v is not None}
        raw_registration = _first_value(normalized_row, _REGISTRATION_ALIASES)
        registration = _normalize_registration(raw_registration)
        if not registration:
            return

        record = {
            "registration": registration,
            "owner": _first_value(normalized_row, _OWNER_ALIASES),
            "type": _first_value(normalized_row, _TYPE_ALIASES),
        }
        record = {key: value for key, value in record.items() if value}

        for candidate in _registration_candidates(registration):
            self._by_registration[candidate] = record

        icao = _normalize_icao(_first_value(normalized_row, _ICAO_ALIASES))
        if icao:
            self._by_icao[icao] = record


def _normalize_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key).strip().lower()).strip("_")


def _first_value(row: dict[str, str], aliases: tuple[str, ...]) -> str:
    for alias in aliases:
        if value := row.get(alias):
            return value.strip()
    return ""


def _normalize_registration(registration: str | None) -> str:
    value = re.sub(r"[\s-]+", "", registration or "").upper()
    if value and value[0].isdigit():
        value = f"N{value}"
    return value


def _registration_candidates(registration: str | None) -> tuple[str, ...]:
    normalized = _normalize_registration(registration)
    if not normalized:
        return ()
    candidates = [normalized]
    if normalized.startswith("N") and len(normalized) > 1:
        candidates.append(normalized[1:])
    return tuple(candidates)


def _normalize_icao(icao: str | None) -> str:
    value = (icao or "").strip().lower()
    return value if re.fullmatch(r"[0-9a-f]{6}", value) else ""
