"""FAA registry enrichment from a local releasable aircraft CSV."""

from __future__ import annotations

import asyncio
import csv
import logging
import re
from itertools import chain
from pathlib import Path
from typing import Any

logger = logging.getLogger("airwatch.enrichment")

_REGISTRATION_ALIASES = ("registration", "n_number", "nnumber", "tail", "tail_number")
_ICAO_ALIASES = ("icao", "icao24", "hex", "mode_s_code_hex", "mode_s_hex")
_OWNER_ALIASES = ("owner", "name", "registrant", "registered_owner")
_TYPE_ALIASES = ("type", "aircraft_type", "type_aircraft", "typecode", "mfr_mdl_code", "model")

# Each small file read briefly releases the GIL. Interleaving those with parsing keeps
# resetting the interpreter's thread-switch timer and starves the event loop for
# hundreds of milliseconds, so read lines in large batches instead.
_READ_BATCH_CHARS = 1024 * 1024

_Index = dict[str, dict[str, str]]


class FaaRegistry:
    """Lazy local FAA CSV index keyed by registration and ICAO hex."""

    def __init__(self, csv_path: str | Path | None = None, *, enabled: bool = True) -> None:
        self.csv_path = Path(csv_path).expanduser() if csv_path else None
        self.enabled = enabled
        self._loaded = False
        self._load_task: asyncio.Task[None] | None = None
        self._by_registration: _Index = {}
        self._by_icao: _Index = {}

    async def lookup(self, registration: str | None) -> dict[str, str] | None:
        """Return FAA data for a registration, or ``None`` when unavailable."""
        if not self.enabled or not registration:
            return None
        await self._ensure_loaded()
        for candidate in _registration_candidates(registration):
            if record := self._by_registration.get(candidate):
                return dict(record)
        return None

    async def lookup_icao(self, icao: str | None) -> dict[str, str] | None:
        """Return FAA data for an ICAO hex ID, or ``None`` when unavailable."""
        if not self.enabled or not icao:
            return None
        await self._ensure_loaded()
        normalized = _normalize_icao(icao)
        if not normalized:
            return None
        if record := self._by_icao.get(normalized):
            return dict(record)
        return None

    async def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        # A finished task without a loaded index was cancelled by loop shutdown.
        if self._load_task is None or self._load_task.done():
            self._load_task = asyncio.create_task(self._load())
        await asyncio.shield(self._load_task)

    async def _load(self) -> None:
        if self.csv_path:
            self._by_registration, self._by_icao = await asyncio.to_thread(
                _read_registry, self.csv_path
            )
        self._loaded = True


def _read_registry(csv_path: Path) -> tuple[_Index, _Index]:
    """Parse the CSV into registration and ICAO indexes, both empty on failure."""
    by_registration: _Index = {}
    by_icao: _Index = {}
    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            batches = iter(lambda: fh.readlines(_READ_BATCH_CHARS), [])
            reader = csv.DictReader(chain.from_iterable(batches))
            columns = {name: _normalize_key(name) for name in reader.fieldnames or ()}
            for row in reader:
                try:
                    _index_row(row, columns, by_registration, by_icao)
                except Exception as exc:
                    logger.debug("Skipping malformed FAA registry row: %s", exc, exc_info=True)
    except Exception as exc:
        logger.warning("Failed to load FAA registry CSV %s: %s", csv_path, exc)
        return {}, {}
    return by_registration, by_icao


def _index_row(
    row: dict[str, Any],
    columns: dict[str, str],
    by_registration: _Index,
    by_icao: _Index,
) -> None:
    # DictReader stores surplus cells under a None key, which has no column.
    normalized_row = {
        columns[k]: v.strip() for k, v in row.items() if k in columns and v is not None
    }
    registration = _normalize_registration(_first_value(normalized_row, _REGISTRATION_ALIASES))
    if not registration:
        return

    record = {
        "registration": registration,
        "owner": _first_value(normalized_row, _OWNER_ALIASES),
        "type": _first_value(normalized_row, _TYPE_ALIASES),
    }
    record = {key: value for key, value in record.items() if value}

    for candidate in _registration_candidates(registration):
        by_registration[candidate] = record

    icao = _normalize_icao(_first_value(normalized_row, _ICAO_ALIASES))
    if icao:
        by_icao[icao] = record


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
