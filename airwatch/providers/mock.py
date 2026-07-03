"""Mock ADS-B provider for offline development and tests."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ..geo import destination_point
from ..models import Aircraft, utcnow
from .adsbexchange import _clean_str, _to_float, _to_int
from .base import AircraftProvider

DEFAULT_CENTER = (47.61, -122.33)
SYNTHETIC_START = datetime(2026, 1, 1, tzinfo=UTC)


def _at(center: tuple[float, float], bearing: float, distance_miles: float) -> tuple[float, float]:
    return destination_point(center[0], center[1], bearing, distance_miles)


def _aircraft(
    *,
    icao: str,
    callsign: str | None,
    registration: str | None,
    lat: float,
    lon: float,
    altitude_ft: int | None,
    speed_kt: float | None,
    heading: float | None,
    aircraft_type: str,
    timestamp: datetime,
    vertical_rate: int | None = 0,
) -> Aircraft:
    return Aircraft(
        icao=icao,
        callsign=callsign,
        registration=registration,
        latitude=round(lat, 6),
        longitude=round(lon, 6),
        altitude_ft=altitude_ft,
        ground_speed_kt=speed_kt,
        heading=heading % 360 if heading is not None else None,
        vertical_rate=vertical_rate,
        aircraft_type=aircraft_type,
        source="mock",
        timestamp=timestamp,
    )


def synthetic_aircraft(
    step: int,
    center: tuple[float, float] = DEFAULT_CENTER,
    timestamp: datetime | None = None,
) -> list[Aircraft]:
    """Return a deterministic synthetic aircraft snapshot for a time step.

    ``step`` drives the (deterministic) flight-pattern phase. ``timestamp``
    sets the observation time; when omitted it defaults to the fixed
    ``SYNTHETIC_START`` epoch so tests and scenario files stay reproducible.
    The live :class:`MockProvider` passes a real, "now"-anchored timestamp so
    the engine's recency/duration logic behaves like a real feed.
    """
    if timestamp is None:
        timestamp = SYNTHETIC_START + timedelta(seconds=step)
    aircraft: list[Aircraft] = []

    orbit_bearing = (step * 1.5) % 360
    lat, lon = _at(center, orbit_bearing, 3.2)
    aircraft.append(
        _aircraft(
            icao="a0b001",
            callsign="ORBIT1",
            registration="N100AW",
            lat=lat,
            lon=lon,
            altitude_ft=8500,
            speed_kt=115,
            heading=orbit_bearing + 90,
            aircraft_type="C182",
            timestamp=timestamp,
        )
    )

    phase = step % 240
    if phase < 90:
        frac = phase / 90
        base_bearing, along, heading = 270, 7.0 - 14.0 * frac, 90
    elif phase < 120:
        base_bearing, along, heading = 90, 7.0, 90 + (phase - 90) * 6
    elif phase < 210:
        frac = (phase - 120) / 90
        base_bearing, along, heading = 90, 7.0 - 14.0 * frac, 270
    else:
        base_bearing, along, heading = 270, 7.0, 270 + (phase - 210) * 6
    lat, lon = _at(_at(center, 180, 2.0), base_bearing, along)
    aircraft.append(
        _aircraft(
            icao="a0b002",
            callsign="RACE22",
            registration="N222AW",
            lat=lat,
            lon=lon,
            altitude_ft=6200,
            speed_kt=135,
            heading=heading,
            aircraft_type="BE20",
            timestamp=timestamp,
        )
    )

    hover_bearing = (step * 4) % 360
    lat, lon = _at(_at(center, 45, 1.1), hover_bearing, 0.15 + 0.04 * math.sin(step / 30))
    aircraft.append(
        _aircraft(
            icao="a0b003",
            callsign="HOVER3",
            registration="N333AW",
            lat=lat,
            lon=lon,
            altitude_ft=650,
            speed_kt=14,
            heading=hover_bearing,
            aircraft_type="H60",
            timestamp=timestamp,
            vertical_rate=25,
        )
    )

    pass_phase = step % 180
    outbound = pass_phase < 90
    frac = (pass_phase if outbound else pass_phase - 90) / 90
    distance = -9.0 + 18.0 * frac
    crossing_bearing = 90 if distance >= 0 else 270
    lat, lon = _at(_at(center, 0, 3.0), crossing_bearing, abs(distance))
    aircraft.append(
        _aircraft(
            icao="a0b004",
            callsign="PASS04",
            registration="N404AW",
            lat=lat,
            lon=lon,
            altitude_ft=4500,
            speed_kt=210,
            heading=90 if outbound else 270,
            aircraft_type="PC12",
            timestamp=timestamp,
        )
    )

    loiter_bearing = (step * 0.9 + 120 * math.sin(step / 180)) % 360
    lat, lon = _at(_at(center, 225, 1.8), loiter_bearing, 0.9 + 0.25 * math.sin(step / 70))
    aircraft.append(
        _aircraft(
            icao="a0b005",
            callsign="LOW05",
            registration="N505AW",
            lat=lat,
            lon=lon,
            altitude_ft=950,
            speed_kt=48,
            heading=loiter_bearing + 35,
            aircraft_type="C172",
            timestamp=timestamp,
        )
    )

    transit_specs = (
        ("a0b101", "SKY101", "N101AW", 315, 22.0, 135, 36000, 435, "B738"),
        ("a0b102", "JET102", "N102AW", 35, 18.0, 215, 28000, 390, "A320"),
        ("a0b103", "CARGO3", "N103AW", 260, 24.0, 80, 32000, 410, "B763"),
        ("a0b104", "MED104", "N104AW", 170, 14.0, 350, 12000, 260, "E55P"),
    )
    for icao, callsign, registration, start_bearing, start_dist, heading, alt, speed, ac_type in transit_specs:
        miles = ((step / 3600) * speed) % (start_dist * 2)
        lat, lon = _at(_at(center, start_bearing, start_dist), heading, miles)
        aircraft.append(
            _aircraft(
                icao=icao,
                callsign=callsign,
                registration=registration,
                lat=lat,
                lon=lon,
                altitude_ft=alt,
                speed_kt=speed,
                heading=heading,
                aircraft_type=ac_type,
                timestamp=timestamp,
            )
        )

    anon_bearing = (step * 0.6 + 250) % 360
    lat, lon = _at(center, anon_bearing, 5.5)
    aircraft.append(
        _aircraft(
            icao="a0b999",
            callsign=None,
            registration=None,
            lat=lat,
            lon=lon,
            altitude_ft=17500,
            speed_kt=305,
            heading=anon_bearing + 20,
            aircraft_type="LJ45",
            timestamp=timestamp,
        )
    )

    return aircraft


def write_sample_scenario(
    path: str | Path,
    *,
    steps: int = 6,
    center: tuple[float, float] = DEFAULT_CENTER,
    interval_seconds: int = 30,
) -> Path:
    """Write a JSONL replay scenario containing synthetic snapshots."""
    scenario_path = Path(path)
    with scenario_path.open("w", encoding="utf-8") as fh:
        for idx in range(steps):
            step = idx * interval_seconds
            snapshot = {
                "t": step,
                "aircraft": [aircraft.to_dict() for aircraft in synthetic_aircraft(step, center)],
            }
            fh.write(json.dumps(snapshot) + "\n")
    return scenario_path


class MockProvider(AircraftProvider):
    """Offline provider with synthetic and JSONL replay scenarios."""

    name = "mock"

    def __init__(self, options: dict[str, Any] | None = None) -> None:
        options = options or {}
        self.scenario = str(options.get("scenario") or "synthetic")
        self.poll_interval_seconds = int(options.get("poll_interval_seconds", 30))
        self.center = _center_from_options(options)
        self._start_step = int(options.get("step", 0))
        # Simulated clock anchored at construction so successive snapshots carry
        # advancing, near-"now" timestamps (works for both compressed simulate
        # runs and real-time polling).
        self._base_time = utcnow()
        self._elapsed = 0
        self._snapshot_index = 0
        self._snapshots = (
            _load_scenario(Path(self.scenario)) if self.scenario != "synthetic" else []
        )

    async def get_aircraft(self) -> list[Aircraft]:
        """Return the next synthetic or replayed aircraft snapshot."""
        if self.scenario == "synthetic":
            ts = self._base_time + timedelta(seconds=self._elapsed)
            step = self._start_step + self._elapsed
            aircraft = synthetic_aircraft(step, self.center, timestamp=ts)
            self._elapsed += self.poll_interval_seconds
            return aircraft

        ts = self._base_time + timedelta(seconds=self._elapsed)
        snapshot = self._snapshots[self._snapshot_index]
        self._snapshot_index = (self._snapshot_index + 1) % len(self._snapshots)
        self._elapsed += self.poll_interval_seconds
        # Re-stamp replayed snapshots onto the live clock so recency logic works.
        out: list[Aircraft] = []
        for ac in snapshot:
            data = ac.to_dict()
            data["timestamp"] = ts.isoformat()
            out.append(Aircraft.from_dict(data))
        return out


def _center_from_options(options: dict[str, Any]) -> tuple[float, float]:
    raw_center = options.get("center")
    if isinstance(raw_center, dict):
        lat = _to_float(raw_center.get("lat"))
        lon = _to_float(raw_center.get("lon"))
    elif isinstance(raw_center, (list, tuple)) and len(raw_center) >= 2:
        lat = _to_float(raw_center[0])
        lon = _to_float(raw_center[1])
    else:
        lat = _to_float(options.get("lat"))
        lon = _to_float(options.get("lon"))
    return (
        lat if lat is not None else DEFAULT_CENTER[0],
        lon if lon is not None else DEFAULT_CENTER[1],
    )


def _load_scenario(path: Path) -> list[list[Aircraft]]:
    snapshots: list[list[Aircraft]] = []
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Mock scenario file is empty: {path}")

    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        for line_number, line in enumerate(text.splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            raw = json.loads(line)
            snapshots.extend(_snapshots_from_json(raw, line_number=line_number))
    else:
        snapshots.extend(_snapshots_from_json(raw))

    if not snapshots:
        raise ValueError(f"Mock scenario file has no aircraft snapshots: {path}")
    return snapshots


def _snapshots_from_json(raw: Any, *, line_number: int = 0) -> list[list[Aircraft]]:
    if isinstance(raw, dict) and "aircraft" in raw:
        return [_parse_snapshot(raw, line_number=line_number)]
    if isinstance(raw, list):
        if all(isinstance(item, dict) and "aircraft" in item for item in raw):
            return [_parse_snapshot(item, line_number=index) for index, item in enumerate(raw)]
        return [_parse_aircraft_list(raw, timestamp=SYNTHETIC_START + timedelta(seconds=line_number))]
    raise ValueError("Mock scenario entries must be snapshots or aircraft lists")


def _parse_snapshot(raw: dict[str, Any], *, line_number: int) -> list[Aircraft]:
    timestamp = _timestamp(raw.get("t"), fallback=SYNTHETIC_START + timedelta(seconds=line_number))
    aircraft = raw.get("aircraft")
    if not isinstance(aircraft, list):
        raise ValueError("Mock scenario snapshot 'aircraft' must be a list")
    return _parse_aircraft_list(aircraft, timestamp=timestamp)


def _parse_aircraft_list(raw_aircraft: Iterable[Any], *, timestamp: datetime) -> list[Aircraft]:
    parsed: list[Aircraft] = []
    for raw in raw_aircraft:
        aircraft = _scenario_aircraft(raw, timestamp=timestamp)
        if aircraft is not None:
            parsed.append(aircraft)
    return parsed


def _scenario_aircraft(raw: Any, *, timestamp: datetime) -> Aircraft | None:
    if not isinstance(raw, dict):
        return None
    if "icao" in raw:
        data = dict(raw)
        if data.get("timestamp") is None:
            data["timestamp"] = timestamp.isoformat()
        if data.get("source") is None:
            data["source"] = "mock"
        return Aircraft.from_dict(data)

    icao = _clean_str(raw.get("hex"))
    if not icao:
        return None
    return Aircraft(
        icao=icao,
        callsign=_clean_str(raw.get("flight")),
        registration=_clean_str(raw.get("r")),
        latitude=_to_float(raw.get("lat")),
        longitude=_to_float(raw.get("lon")),
        altitude_ft=_to_int(raw.get("alt_baro")),
        ground_speed_kt=_to_float(raw.get("gs")),
        heading=_to_float(raw.get("track")),
        vertical_rate=_to_int(raw.get("baro_rate")),
        aircraft_type=_clean_str(raw.get("t")),
        source="mock",
        timestamp=timestamp,
    )


def _timestamp(value: Any, *, fallback: datetime) -> datetime:
    if value is None:
        return fallback
    if isinstance(value, (int, float)):
        return SYNTHETIC_START + timedelta(seconds=float(value))
    try:
        timestamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return fallback
    return timestamp if timestamp.tzinfo is not None else timestamp.replace(tzinfo=UTC)
