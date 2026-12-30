"""Local dashboard aggregates, bucketed by UTC ingestion time, not provider clocks."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean, pstdev
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI

from airwatch.geo import Geofence
from airwatch.models import Aircraft, Detection, utcnow

if TYPE_CHECKING:
    from airwatch.engine import DetectionEngine

_HOUR = 3600
_DAY = 24 * _HOUR
_GRID = 50  # 0.02 degrees per cell
_MIN_COVERAGE = 0.8
_MIN_HISTORY = 3
_ROUTES_TTL = 300  # seconds; dashboards refresh every minute
_SCHEMA = """
CREATE TABLE IF NOT EXISTS coverage(hour INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS poll_spans(start INTEGER PRIMARY KEY, stop INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS traffic(
    hour INTEGER, icao TEXT, first INTEGER, last INTEGER,
    lat INTEGER, lon INTEGER, visits INTEGER, PRIMARY KEY(hour, icao));
CREATE INDEX IF NOT EXISTS previous ON traffic(icao, hour DESC);
CREATE TABLE IF NOT EXISTS zones(
    day INTEGER, name TEXT, icao TEXT, PRIMARY KEY(day, name, icao));
CREATE TABLE IF NOT EXISTS hits(
    day INTEGER, kind TEXT, name TEXT, count INTEGER, PRIMARY KEY(day, kind, name));
CREATE TABLE IF NOT EXISTS heat(
    day INTEGER, lat INTEGER, lon INTEGER, count INTEGER, PRIMARY KEY(day, lat, lon));
CREATE TABLE IF NOT EXISTS routes(
    day INTEGER, y INTEGER, x INTEGER, lat INTEGER, lon INTEGER, count INTEGER,
    PRIMARY KEY(day, y, x, lat, lon));
CREATE TABLE IF NOT EXISTS crossings(
    day INTEGER, y INTEGER, x INTEGER, lat INTEGER, lon INTEGER, icao TEXT, count INTEGER,
    PRIMARY KEY(day, y, x, lat, lon, icao));
"""


class Insights:
    """One database per feed (use separate paths for simulation and live data)."""

    def __init__(self, path: Path, poll_seconds: int = 30):
        self.path = path
        self.poll_seconds = max(1, int(poll_seconds))
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)
        self._pruned: int | None = None
        self._routes_lock = Lock()
        self._routes: tuple[int, float, list[dict[str, Any]]] | None = None

    def record(
        self, aircraft: list[Aircraft], detections: list[Detection], geofences: list[Geofence]
    ) -> None:
        now = int(utcnow().timestamp())
        day, hour = now - now % _DAY, now - now % _HOUR
        with closing(sqlite3.connect(self.path)) as db, db:
            if self._pruned != day:
                cutoff = day - 27 * _DAY
                for table in ("coverage", "traffic"):
                    db.execute(f"DELETE FROM {table} WHERE hour < ?", (cutoff,))
                db.execute("DELETE FROM poll_spans WHERE start < ?", (cutoff,))
                for table in ("zones", "hits", "heat", "routes", "crossings"):
                    db.execute(f"DELETE FROM {table} WHERE day < ?", (cutoff,))
            db.execute("INSERT OR IGNORE INTO coverage VALUES (?)", (hour,))
            # Extend contiguous coverage, but never bridge a missed poll or UTC hour.
            stop = min(hour + _HOUR, now + self.poll_seconds)
            span = db.execute(
                "SELECT start, stop FROM poll_spans WHERE start BETWEEN ? AND ? ORDER BY start DESC LIMIT 1",
                (hour, now),
            ).fetchone()
            if span and span[1] >= now:
                db.execute("UPDATE poll_spans SET stop=max(stop, ?) WHERE start=?", (stop, span[0]))
            else:
                db.execute("INSERT INTO poll_spans VALUES (?, ?)", (now, stop))
            for ac in aircraft:
                lat, lon = ac.latitude, ac.longitude
                if not ac.icao or lat is None or lon is None:
                    continue
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    continue
                cell = round(lat * _GRID), round(lon * _GRID)
                prior = db.execute(
                    "SELECT last, lat, lon FROM traffic WHERE icao=? ORDER BY hour DESC LIMIT 1",
                    (ac.icao,),
                ).fetchone()
                visit = prior is None or now - prior[0] >= 1800
                if not visit and prior[1:] != cell and 0 < now - prior[0] <= 2 * self.poll_seconds:
                    db.execute(
                        """INSERT INTO crossings VALUES (?, ?, ?, ?, ?, ?, 1)
                           ON CONFLICT DO UPDATE SET count=count+1""",
                        (day, *prior[1:], *cell, ac.icao),
                    )
                db.execute(
                    """INSERT INTO traffic VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT DO UPDATE SET last=excluded.last, lat=excluded.lat,
                       lon=excluded.lon, visits=visits+excluded.visits""",
                    (hour, ac.icao, now, now, *cell, visit),
                )
                db.execute(
                    """INSERT INTO heat VALUES (?, ?, ?, 1)
                       ON CONFLICT DO UPDATE SET count=count+1""",
                    (day, *cell),
                )
                db.executemany(
                    "INSERT OR IGNORE INTO zones VALUES (?, ?, ?)",
                    ((day, f.name, ac.icao) for f in geofences if f.contains(lat, lon)),
                )
            db.executemany(
                """INSERT INTO hits VALUES (?, ?, ?, 1)
                   ON CONFLICT DO UPDATE SET count=count+1""",
                ((day, d.detection_type, d.geofence_name or "") for d in detections),
            )
        self._pruned = day

    def summary(self) -> dict[str, Any]:
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            now = int(utcnow().timestamp())
            report = _report(db, now, self.poll_seconds)
            report["routes"] = self._cached_routes(db, now - now % _DAY)
            return report

    def _cached_routes(self, db: sqlite3.Connection, day: int) -> list[dict[str, Any]]:
        """Reuse the slowest query briefly; concurrent callers wait for one computation.

        The day fixes the query window, and pruning only removes rows outside it.
        """
        with self._routes_lock:
            cached = self._routes
            if cached is None or cached[0] != day or monotonic() >= cached[1]:
                routes = _routes(db, day)
                cached = self._routes = (day, monotonic() + _ROUTES_TTL, routes)
            return [dict(route) for route in cached[2]]


def _coverage(db: sqlite3.Connection, start: int, now: int) -> dict[int, list[tuple[int, int]]]:
    """Merge overlapping successful poll intervals; never interpolate through outages."""
    spans: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for stamp, stop in db.execute(
        "SELECT start, stop FROM poll_spans WHERE start BETWEEN ? AND ? ORDER BY start",
        (start, now),
    ):
        hour = stamp - stamp % _HOUR
        end = min(stop, now + 1)
        intervals = spans[hour]
        if intervals and intervals[-1][1] >= stamp:
            intervals[-1] = (intervals[-1][0], max(intervals[-1][1], end))
        else:
            intervals.append((stamp, end))
    return spans


def _baseline(
    db: sqlite3.Connection, now: int, spans: dict[int, list[tuple[int, int]]], poll_seconds: int
) -> dict[str, Any]:
    hour = now - now % _HOUR
    elapsed = now - hour + 1
    weekday = datetime.fromtimestamp(hour, UTC).weekday()

    def coverage(slot: int) -> float:
        return (
            sum(
                min(end, slot + elapsed) - begin
                for begin, end in spans.get(slot, [])
                if begin < slot + elapsed
            )
            / elapsed
        )

    def count(slot: int) -> int:
        return db.execute(
            "SELECT count(*) FROM traffic WHERE hour=? AND first<?", (slot, slot + elapsed)
        ).fetchone()[0]

    # Compare only like portions of the hour. Weekend traffic is a separate population.
    same_day, same_group = [], []
    for days in range(1, 28):
        slot = hour - days * _DAY
        prior_weekday = (weekday - days) % 7
        if (prior_weekday < 5) != (weekday < 5) or coverage(slot) < _MIN_COVERAGE:
            continue
        total = count(slot)
        same_group.append(total)
        if prior_weekday == weekday:
            same_day.append(total)
    exact = len(same_day) >= _MIN_HISTORY
    sample = same_day if exact else same_group
    ratio = coverage(hour)
    current = count(hour)
    mean = fmean(sample) if sample else None
    stale = hour not in spans or now - spans[hour][-1][1] >= poll_seconds
    ready = not stale and ratio >= _MIN_COVERAGE and elapsed >= 300 and len(sample) >= _MIN_HISTORY
    unusual = ready and mean is not None and current >= max(3, 2 * mean, mean + 2 * pstdev(sample))
    return {
        "hours": len(sample),
        "mean": round(mean, 1) if mean is not None else None,
        "unusual": unusual,
        "elapsed_seconds": elapsed,
        "stale": stale,
        "coverage": round(ratio, 3),
        "comparison": "same weekday" if exact else ("weekdays" if weekday < 5 else "weekends"),
        "confidence": ("high" if exact or len(sample) >= 7 else "moderate") if ready else "low",
    }


def _narrative(
    today: dict[str, int],
    coverage: float | None,
    zones: list[dict[str, Any]],
    detections: list[dict[str, Any]],
    baseline: dict[str, Any],
) -> str:
    if coverage is None:
        return "No observations recorded today. Traffic levels are unknown."
    sentences = [
        f"Observed {today['aircraft']} distinct aircraft today, including {today['new']} new to local history.",
        f"Successful polls covered {coverage:.0%} of the UTC day so far."
        if coverage >= 0.01
        else "Poll coverage is unavailable or below 1% today.",
    ]
    if coverage < _MIN_COVERAGE:
        sentences.append("Gaps may hide visits.")
    if zones and zones[0]["aircraft"]:
        sentences.append(
            f"The busiest monitored area was {zones[0]['name']} ({zones[0]['aircraft']} aircraft)."
        )
    if detections:
        top = detections[0]
        sentences.append(f"Most common alert: {top['kind'].replace('_', ' ')} ({top['hits']}).")
    if baseline["unusual"]:
        sentences.append("Traffic this hour is unusually high.")
    return " ".join(sentences)


def _routes(db: sqlite3.Connection, day: int) -> list[dict[str, Any]]:
    # Legacy routes lack identities; retain them until expiry without inventing evidence.
    cursor = db.execute(
        """SELECT y*1.0/? y, x*1.0/? x, lat*1.0/? lat, lon*1.0/? lon, sum(count) count,
                  count(DISTINCT icao) aircraft, count(DISTINCT day) days
           FROM crossings WHERE day BETWEEN ? AND ? GROUP BY y,x,lat,lon
           HAVING count(DISTINCT icao)>=2 AND count(DISTINCT day)>=2
           ORDER BY days DESC, aircraft DESC, count DESC, y,x,lat,lon LIMIT 100""",
        (_GRID, _GRID, _GRID, _GRID, day - 27 * _DAY, day),
    )
    return [dict(row) for row in cursor]


def _report(db: sqlite3.Connection, now: int, poll_seconds: int) -> dict[str, Any]:
    day, hour = now - now % _DAY, now - now % _HOUR
    start = day - 27 * _DAY
    spans = _coverage(db, start, now)
    covered = {slot: sum(b - a for a, b in intervals) for slot, intervals in spans.items()}

    def rows(query: str, *args: int) -> list[dict[str, Any]]:
        return [dict(row) for row in db.execute(query, args)]

    def trend(size: int, n: int, end: int) -> list[dict[str, Any]]:
        first = end - (n - 1) * size
        counts = dict(
            db.execute(
                """SELECT (c.hour-?)/?, count(DISTINCT t.icao)
                   FROM coverage c LEFT JOIN traffic t USING(hour)
                   WHERE c.hour BETWEEN ? AND ? GROUP BY 1""",
                (first, size, first, hour),
            )
        )
        bins = []
        for i in range(n):
            begin = first + i * size
            stop = min(begin + size, now + 1)
            seconds = sum(covered.get(t, 0) for t in range(begin, stop, _HOUR))
            bins.append(
                {
                    "start": begin,
                    "count": counts.get(i),
                    "coverage": round(seconds / (stop - begin), 3) if i in counts else None,
                }
            )
        return bins

    hourly = trend(_HOUR, 24, hour)
    daily = trend(_DAY, 7, day)
    weekly = trend(_DAY * 7, 4, day - 6 * _DAY)
    baseline = _baseline(db, now, spans, poll_seconds)
    visitors = rows(
        """SELECT icao, sum(visits) visits, count(DISTINCT hour/86400) days
           FROM traffic WHERE hour>=? GROUP BY icao
           HAVING sum(visits)>1 ORDER BY sum(visits) DESC, days DESC, icao LIMIT 6""",
        start,
    )
    recurring = rows(
        """SELECT icao, hour/3600%24 AS slot, count(*) days FROM traffic
           WHERE hour>=? AND visits>0 GROUP BY icao, slot HAVING count(*)>=2
           ORDER BY days DESC, icao, slot LIMIT 6""",
        start,
    )
    first_seen = rows(
        """SELECT icao, min(first) AS seen, count(*) OVER () AS total FROM traffic
           WHERE hour>=? GROUP BY icao HAVING min(first)>=?
           ORDER BY seen DESC, icao LIMIT 6""",
        start,
        day,
    )
    zones = rows(
        """SELECT name, sum(aircraft) aircraft, sum(hits) hits FROM (
           SELECT name, count(*) aircraft, 0 hits FROM zones WHERE day=? GROUP BY name
           UNION ALL SELECT name, 0, count FROM hits WHERE day=? AND name!='')
           GROUP BY name ORDER BY aircraft DESC, name""",
        day,
        day,
    )
    detections = rows(
        """SELECT kind, sum(count) hits FROM hits WHERE day=? GROUP BY kind
           ORDER BY hits DESC, kind""",
        day,
    )
    heat = rows(
        """SELECT lat*1.0/? lat, lon*1.0/? lon, count FROM heat
           WHERE day=? ORDER BY count DESC LIMIT 500""",
        _GRID,
        _GRID,
        day,
    )
    today = {
        "aircraft": daily[-1]["count"] or 0,
        "new": first_seen[0]["total"] if first_seen else 0,
        "hits": sum(d["hits"] for d in detections),
    }
    return {
        "enabled": True,
        "now": now,
        "today": today,
        "narrative": _narrative(today, daily[-1]["coverage"], zones, detections, baseline),
        "hourly": hourly,
        "daily": daily,
        "weekly": weekly,
        "baseline": baseline,
        "frequent": visitors,
        "recurring": recurring,
        "first_seen": first_seen,
        "zones": zones,
        "detections": detections,
        "heat": heat,
    }


def register_insights(app: FastAPI, engine: DetectionEngine) -> None:
    @app.get("/api/insights")
    def insights() -> dict[str, Any]:
        history = getattr(engine, "insights", None)
        return history.summary() if history is not None else {"enabled": False}
