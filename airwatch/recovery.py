"""Best-effort persistence for a single engine's sequential polling loop.

Only writes attempted against a configured repository can be recovered. Pending
rows live in memory: restart, overflow and retry exhaustion can lose data.
PostgreSQL write keys deduplicate identical persisted payloads, including after
an ambiguous commit; legacy rows are not backfilled. A changed payload is a
new observation. Neither notifications nor detector side effects are replayed.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass

from airwatch.db.repository import Repository
from airwatch.models import Aircraft, Detection

logger = logging.getLogger(__name__)

_MAX_PENDING_ROWS = 10_000
_MAX_RETRIES = 3
_RETRIES_PER_CYCLE = 16
_WRITE_TIMEOUT = 5.0


@dataclass
class _Write:
    payload: Sequence[Aircraft] | Detection
    retries: int = 0

    @property
    def rows(self) -> int:
        return 1 if isinstance(self.payload, Detection) else len(self.payload)


class WriteRecovery:
    """Retry failed batches once per polling cycle, without blocking on sleeps."""

    def __init__(self, repository: Repository | None) -> None:
        self._repository = repository
        self._pending: deque[_Write] = deque()
        self._pending_rows = 0

    async def insert_tracks(self, positioned: Sequence[Aircraft]) -> None:
        if positioned:
            await self._attempt(_Write(positioned))

    async def insert_detection(self, det: Detection) -> None:
        await self._attempt(_Write(det))

    async def retry_pending(self) -> None:
        """Cap replay work; rotate failed writes so one cannot starve the rest."""
        for _ in range(min(_RETRIES_PER_CYCLE, len(self._pending))):
            write = self._pending.popleft()
            self._pending_rows -= write.rows
            write.retries += 1
            if not await self._attempt(write):
                break

    async def _attempt(self, write: _Write) -> bool:
        if self._repository is None:
            return True
        kind = "detection" if isinstance(write.payload, Detection) else "tracks"
        try:
            async with asyncio.timeout(_WRITE_TIMEOUT):
                if isinstance(write.payload, Detection):
                    await self._repository.insert_detection(write.payload)
                else:
                    await self._repository.insert_tracks(write.payload)
            return True
        except Exception:
            if write.retries >= _MAX_RETRIES:
                logger.error(
                    "dropping %s (%d rows): retries exhausted", kind, write.rows, exc_info=True
                )
            elif self._pending_rows + write.rows > _MAX_PENDING_ROWS:
                logger.error(
                    "dropping %s (%d rows): retry queue full", kind, write.rows, exc_info=True
                )
            else:
                # The engine may reuse mutable aircraft and detection metadata.
                self._pending.append(write if write.retries else deepcopy(write))
                self._pending_rows += write.rows
                logger.warning("failed to persist %s; queued for retry", kind, exc_info=True)
            return False
