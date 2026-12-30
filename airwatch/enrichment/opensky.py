"""OpenSky aircraft metadata client."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import Enum
from typing import Any

try:  # aiohttp is optional at runtime for disabled enrichment.
    import aiohttp
except ImportError:  # pragma: no cover - exercised only when optional deps are absent.
    aiohttp = None  # type: ignore[assignment]

logger = logging.getLogger("airwatch.enrichment")

_UNAVAILABLE_RETRY_SECONDS = 60.0
_REPEAT_FAILURE_RETRY_SECONDS = 300.0
_NOT_FOUND_RETRY_SECONDS = 300.0
_MAX_RETRY_AFTER_SECONDS = 86_400.0
_MAX_CACHE_ENTRIES = 10_000


class _InvalidMetadata:
    pass


_INVALID_METADATA = _InvalidMetadata()


class _LookupOutcome(Enum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    INVALID = "invalid"  # this record only; does not pause other lookups
    UNAVAILABLE = "unavailable"
    RATE_LIMITED = "rate limited"


@dataclass(frozen=True, slots=True)
class _LookupResult:
    outcome: _LookupOutcome
    metadata: dict[str, str] | None = None
    retry_after_seconds: float | None = None


@dataclass(slots=True)
class _CacheEntry:
    result: _LookupResult
    expires_at: float | None


class OpenSkyClient:
    """Best-effort async client for OpenSky aircraft metadata."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        base_url: str = "https://opensky-network.org/api/metadata/aircraft/icao",
        session: Any | None = None,
        timeout_seconds: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.enabled = enabled
        self.base_url = base_url.rstrip("/")
        self.session = session
        self.timeout_seconds = timeout_seconds
        self._clock = clock
        self._wall_clock = wall_clock or (lambda: datetime.now(UTC))
        self._cache: dict[str, _CacheEntry] = {}
        self._owned_session: Any | None = None
        self._closed = False
        self._cooldown_until = float("-inf")

    async def lookup(self, icao: str | None) -> dict[str, str] | None:
        """Return OpenSky metadata while allowing temporary failures to recover."""
        normalized = (icao or "").strip().lower()
        if not self.enabled or not normalized:
            return None
        now = self._clock()
        cached = self._cache.get(normalized)
        if cached is not None and (cached.expires_at is None or now < cached.expires_at):
            return dict(cached.result.metadata) if cached.result.metadata else None
        if self._closed or self.cooling_down:
            return None
        if aiohttp is None:
            logger.debug("OpenSky lookup skipped because aiohttp is unavailable")
            return None

        try:
            result = await self._fetch(normalized)
        except aiohttp.InvalidURL as exc:
            logger.debug("OpenSky lookup failed for %s: %s", normalized, exc, exc_info=True)
            result = _LookupResult(_LookupOutcome.INVALID)
        except (OSError, aiohttp.ClientError) as exc:  # OSError includes TimeoutError
            logger.debug("OpenSky lookup failed for %s: %s", normalized, exc, exc_info=True)
            result = _LookupResult(_LookupOutcome.UNAVAILABLE)
        except ValueError as exc:
            logger.debug("OpenSky returned invalid data for %s: %s", normalized, exc, exc_info=True)
            result = _LookupResult(_LookupOutcome.INVALID)

        now = self._clock()
        if result.outcome in (_LookupOutcome.UNAVAILABLE, _LookupOutcome.RATE_LIMITED):
            self._start_cooldown(result, now)
        if result.outcome is not _LookupOutcome.RATE_LIMITED:
            self._cache_result(normalized, result, now)
        return dict(result.metadata) if result.metadata else None

    @property
    def cooling_down(self) -> bool:
        """Whether lookups are paused because OpenSky is limiting or unavailable."""
        return self._clock() < self._cooldown_until

    async def close(self) -> None:
        """Stop further requests and close the owned session, if one was opened."""
        self._closed = True
        session, self._owned_session = self._owned_session, None
        if session is not None:
            await session.close()

    def _start_cooldown(self, result: _LookupResult, now: float) -> None:
        delay = _retry_delay(result)
        self._cooldown_until = max(self._cooldown_until, now + delay)
        logger.info("OpenSky %s; pausing lookups for %.0fs", result.outcome.value, delay)

    def _cache_result(self, icao: str, result: _LookupResult, now: float) -> None:
        previous = self._cache.pop(icao, None)
        if result.outcome is _LookupOutcome.FOUND:
            expires_at = None
        elif result.outcome is _LookupOutcome.NOT_FOUND:
            expires_at = now + _NOT_FOUND_RETRY_SECONDS
        else:
            delay = _retry_delay(result)
            if previous is not None and previous.result.outcome is _LookupOutcome.UNAVAILABLE:
                # Outlast the shared cooldown so one aircraft that always fails
                # cannot restart it before the others get a turn.
                delay = max(delay, _REPEAT_FAILURE_RETRY_SECONDS)
            expires_at = now + delay
        while len(self._cache) >= _MAX_CACHE_ENTRIES:
            del self._cache[next(iter(self._cache))]
        self._cache[icao] = _CacheEntry(result, expires_at)

    async def _fetch(self, icao: str) -> _LookupResult:
        session = self.session
        if session is None:
            if self._owned_session is None:
                timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)  # type: ignore[union-attr]
                self._owned_session = aiohttp.ClientSession(timeout=timeout)  # type: ignore[union-attr]
            session = self._owned_session
        return await self._fetch_with_session(session, icao)

    async def _fetch_with_session(self, session: Any, icao: str) -> _LookupResult:
        async with session.get(f"{self.base_url}/{icao}") as response:
            if response.status == 404:
                return _LookupResult(_LookupOutcome.NOT_FOUND)
            if response.status >= 400:
                logger.debug("OpenSky metadata returned HTTP %s for %s", response.status, icao)
                if response.status == 429:
                    outcome = _LookupOutcome.RATE_LIMITED
                elif response.status >= 500:
                    outcome = _LookupOutcome.UNAVAILABLE
                else:
                    outcome = _LookupOutcome.INVALID
                return _LookupResult(
                    outcome,
                    retry_after_seconds=_retry_after_seconds(
                        response.headers.get("Retry-After"),
                        self._wall_clock(),
                    ),
                )
            data = await response.json(content_type=None)
        if not isinstance(data, dict):
            return _LookupResult(_LookupOutcome.INVALID)
        metadata = _extract_metadata(data)
        if isinstance(metadata, _InvalidMetadata):
            return _LookupResult(_LookupOutcome.INVALID)
        if metadata is None:
            return _LookupResult(_LookupOutcome.NOT_FOUND)
        return _LookupResult(_LookupOutcome.FOUND, metadata)


def _extract_metadata(data: dict[str, Any]) -> dict[str, str] | None | _InvalidMetadata:
    raw_values = {
        "registration": data.get("registration"),
        "type": data.get("typecode") or data.get("type") or data.get("model"),
        "manufacturer": data.get("manufacturername") or data.get("manufacturer"),
        "owner": data.get("owner") or data.get("registered_owner"),
    }
    if any(
        value is not None and (isinstance(value, bool) or not isinstance(value, (str, int, float)))
        for value in raw_values.values()
    ):
        return _INVALID_METADATA
    metadata = {
        key: _as_text(value)
        for key, value in raw_values.items()
    }
    metadata = {key: value for key, value in metadata.items() if value}
    return metadata or None


def _as_text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _retry_delay(result: _LookupResult) -> float:
    delay = max(_UNAVAILABLE_RETRY_SECONDS, result.retry_after_seconds or 0.0)
    return min(delay, _MAX_RETRY_AFTER_SECONDS)


def _retry_after_seconds(value: str | None, now: datetime) -> float | None:
    if not value:
        return None
    stripped = value.strip()
    if stripped.isascii() and stripped.isdecimal():
        return float(stripped)
    try:
        deadline = parsedate_to_datetime(stripped)
    except (TypeError, ValueError, OverflowError):
        return None
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=UTC)
    aware_now = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    return max(0.0, (deadline.astimezone(UTC) - aware_now).total_seconds())
