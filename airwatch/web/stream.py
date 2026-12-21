"""Demand-driven SSE snapshots shared by all connected dashboards."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from fastapi.responses import StreamingResponse

if TYPE_CHECKING:
    from airwatch.config import AirWatchConfig
    from airwatch.engine import DetectionEngine


def register_stream(
    app: FastAPI,
    engine: DetectionEngine,
    config: AirWatchConfig,
    collect_state: Callable[[DetectionEngine, AirWatchConfig], Awaitable[dict[str, Any]]],
) -> None:
    interval = max(1, config.map.refresh_seconds)
    lock = asyncio.Lock()
    deadline = 0.0
    payload: dict[str, Any] = {}
    frame = ""
    revision = 0

    async def events() -> AsyncIterator[str]:
        nonlocal deadline, payload, frame, revision
        loop = asyncio.get_running_loop()
        seen = -1
        while True:
            # No producer task or per-client queue: slow readers skip to the latest frame.
            async with lock:
                if loop.time() >= deadline:
                    state = await collect_state(engine, config)
                    content = {key: value for key, value in state.items() if key != "now"}
                    if content != payload:
                        payload = content
                        revision += 1
                    frame = f"data: {json.dumps(state, allow_nan=False, separators=(',', ':'))}\n\n"
                    deadline = loop.time() + interval
            message = frame if seen != revision else "event: heartbeat\ndata: {}\n\n"
            seen = revision
            yield message
            if seen == revision:
                await asyncio.sleep(max(0, deadline - loop.time()))

    @app.get("/api/stream")
    async def stream() -> StreamingResponse:
        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
