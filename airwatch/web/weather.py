"""On-demand aviation observations and precipitation radar metadata."""

from __future__ import annotations

import asyncio
import math
import re
import time
from typing import TYPE_CHECKING, Any

import aiohttp
from fastapi import FastAPI, HTTPException, Query

from airwatch.geo import haversine_miles

if TYPE_CHECKING:
    from airwatch.engine import DetectionEngine

_METAR = "https://aviationweather.gov/api/data/metar"
_RADAR = "https://api.rainviewer.com/public/weather-maps.json"


async def _fetch(url: str, **params: str) -> Any:
    async with (
        aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=7),
            headers={"User-Agent": "AirWatch/0.1 (https://github.com/agorevski/AirWatch)"},
        ) as session,
        session.get(url, params=params) as response,
    ):
        response.raise_for_status()
        return [] if response.status == 204 else await response.json()


async def _stations(lat: float, lon: float) -> list[dict]:
    # Split boxes crossing the date line instead of searching the entire globe.
    span = min(180, 1 / max(0.001, math.cos(math.radians(lat))))
    west, east = lon - span, lon + span
    boxes = [(west, east)]
    if west < -180:
        boxes = [(west + 360, 180), (-180, east)]
    elif east > 180:
        boxes = [(west, 180), (-180, east - 360)]
    nearby: dict[str, dict] = {}
    for left, right in boxes:
        bbox = f"{max(-90, lat - 1)},{left:.4f},{min(90, lat + 1)},{right:.4f}"
        rows = await _fetch(_METAR, bbox=bbox, format="json", taf="true")
        if not isinstance(rows, list):
            raise ValueError("Invalid METAR response")
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("icaoId"), str):
                continue
            try:
                y, x = float(row["lat"]), float(row["lon"])
                observed = int(row["obsTime"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if not (-90 <= y <= 90 and -180 <= x <= 180 and 0 < observed < 1e11):
                continue
            miles = haversine_miles(lat, lon, y, x)
            code = row["icaoId"]
            if miles > 60 or observed <= nearby.get(code, {}).get("obsTime", 0):
                continue
            fields = "name rawOb rawTaf fltCat wdir wspd wgst visib cover"
            station = {k: row[k] for k in fields.split() if isinstance(row.get(k), str)}
            for key in ("wdir", "wspd", "wgst", "visib"):
                value = row.get(key)
                if isinstance(value, (float, int)) and math.isfinite(value):
                    station[key] = value
            clouds = row.get("clouds")
            layers = []
            if isinstance(clouds, list):
                for cloud in clouds:
                    if isinstance(cloud, dict) and isinstance(cloud.get("cover"), str):
                        base = cloud.get("base")
                        layers.append(
                            cloud["cover"] + (f" {base} ft" if isinstance(base, int) else "")
                        )
            nearby[code] = dict(
                station,
                icaoId=code,
                lat=y,
                lon=x,
                obsTime=observed,
                miles=round(miles, 1),
                layers=", ".join(layers),
            )
    return sorted(nearby.values(), key=lambda item: item["miles"])[:12]


async def _frames() -> list[dict]:
    data = await _fetch(_RADAR)
    past = data["radar"]["past"]
    if not isinstance(past, list):
        raise ValueError("Invalid radar response")
    return sorted(
        [
            {"time": frame["time"], "path": frame["path"]}
            for frame in past
            if isinstance(frame, dict)
            and isinstance(frame.get("time"), int)
            and 0 < frame["time"] < 1e11
            and isinstance(frame.get("path"), str)
            and re.fullmatch(r"/v2/radar/[a-zA-Z0-9_-]+", frame["path"])
        ],
        key=lambda frame: frame["time"],
    )


class _Cache:
    """Coalesce concurrent requests and back off failures independently per provider."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.entries: dict[tuple, tuple[float, list[dict] | None]] = {}
        self.next_request = 0.0

    async def get(self, loader, *args: float) -> list[dict] | None:
        async with self.lock:
            now = time.monotonic()
            expires, cached = self.entries.get(args, (0, None))
            if now < expires:
                return cached
            if now < self.next_request:
                return None
            self.next_request = now + 1
            try:
                result = await loader(*args)
            except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError):
                result = None
            self.entries = {k: v for k, v in self.entries.items() if v[0] > now}
            self.entries[args] = (now + (300 if result is not None else 60), result)
            return result


def register_weather(app: FastAPI, engine: DetectionEngine) -> None:
    observations, radar = _Cache(), _Cache()

    @app.get("/api/weather")
    async def weather(
        lat: float | None = Query(None, ge=-90, le=90),
        lon: float | None = Query(None, ge=-180, le=180),
    ) -> dict[str, Any]:
        if lat is None and lon is None and engine.geofences:
            lat, lon = engine.geofences[0].centroid() or (None, None)
        if lat is None or lon is None:
            raise HTTPException(422, "Specify both latitude and longitude")
        lat, lon = round(lat, 1), round(lon, 1)
        stations, frames = await asyncio.gather(
            observations.get(_stations, lat, lon), radar.get(_frames)
        )
        return {"lat": lat, "lon": lon, "stations": stations, "frames": frames}
