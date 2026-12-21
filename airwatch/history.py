"""Local flight history. Each operation owns its connection for use from worker threads."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from airwatch.models import Aircraft, Detection, TrackPoint, utcnow

_APPLICATION_ID = 0x41574853  # AWHS
_MIGRATIONS = (
    (
        """CREATE TABLE observations(
            icao TEXT, timestamp REAL, callsign TEXT, registration TEXT, aircraft_type TEXT,
            latitude REAL, longitude REAL, altitude_ft INTEGER, ground_speed_kt REAL,
            heading REAL, vertical_rate INTEGER, source TEXT,
            PRIMARY KEY(icao,timestamp)) WITHOUT ROWID""",
        "CREATE INDEX observations_time ON observations(timestamp)",
        """CREATE TABLE detections(
            icao TEXT, last_seen REAL, detection_type TEXT, confidence INTEGER,
            latitude REAL, longitude REAL, payload TEXT, zone TEXT,
            PRIMARY KEY(icao,last_seen,detection_type,zone)) WITHOUT ROWID""",
        "CREATE INDEX detections_time ON detections(last_seen)",
        """CREATE TABLE daily(
            day TEXT, icao TEXT, first_seen REAL, last_seen REAL, samples INTEGER,
            callsign TEXT, registration TEXT, aircraft_type TEXT, min_altitude_ft INTEGER,
            max_altitude_ft INTEGER, max_speed_kt REAL, PRIMARY KEY(day,icao)) WITHOUT ROWID""",
        "CREATE INDEX daily_aircraft ON daily(icao,day)",
    ),
)

_ROLLUP = """
INSERT INTO daily VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
ON CONFLICT(day,icao) DO UPDATE SET
    samples=samples+1, first_seen=min(first_seen,excluded.first_seen),
    last_seen=max(last_seen,excluded.last_seen),
    callsign=coalesce(iif(excluded.last_seen>last_seen,excluded.callsign,NULL),
                      callsign,excluded.callsign),
    registration=coalesce(iif(excluded.last_seen>last_seen,excluded.registration,NULL),
                          registration,excluded.registration),
    aircraft_type=coalesce(iif(excluded.last_seen>last_seen,excluded.aircraft_type,NULL),
                           aircraft_type,excluded.aircraft_type),
    min_altitude_ft=coalesce(min(min_altitude_ft,excluded.min_altitude_ft),
                             min_altitude_ft,excluded.min_altitude_ft),
    max_altitude_ft=coalesce(max(max_altitude_ft,excluded.max_altitude_ft),
                             max_altitude_ft,excluded.max_altitude_ft),
    max_speed_kt=coalesce(max(max_speed_kt,excluded.max_speed_kt),
                          max_speed_kt,excluded.max_speed_kt)
"""


def _version(db: sqlite3.Connection, *, allow_empty: bool = False) -> int:
    version = db.execute("PRAGMA user_version").fetchone()[0]
    app = db.execute("PRAGMA application_id").fetchone()[0]
    if allow_empty and not app and not version:
        if not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
            return 0
    if app != _APPLICATION_ID or not 1 <= version <= len(_MIGRATIONS):
        raise ValueError("Not a supported AirWatch history database")
    return version


def _connect(path: Path, mode: str) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=2)


class History:
    """Keep 31 complete UTC days plus today; one sample per ICAO and instant."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            version = _version(db, allow_empty=True)
            for i in range(version, len(_MIGRATIONS)):
                for statement in _MIGRATIONS[i]:
                    db.execute(statement)
                db.execute(f"PRAGMA application_id={_APPLICATION_ID}")
                db.execute(f"PRAGMA user_version={i + 1}")
            db.commit()
            db.execute("PRAGMA journal_mode=WAL")

    @contextmanager
    def reader(self) -> Iterator[sqlite3.Connection]:
        """Provide a read-only snapshot for dashboard queries."""
        with closing(_connect(self.path, "ro")) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            yield db

    def record(self, aircraft: Sequence[Aircraft], detections: Sequence[Detection]) -> None:
        now = utcnow()
        cutoff = (now - timedelta(days=31)).replace(hour=0, minute=0, second=0, microsecond=0)
        lower, upper = cutoff.timestamp(), (now + timedelta(days=1)).timestamp()
        with closing(_connect(self.path, "rw")) as db, db:
            # Drain expired days incrementally rather than deleting 170k+ rows at midnight.
            for table, column, key in (
                ("observations", "timestamp", "icao,timestamp"),
                ("detections", "last_seen", "icao,last_seen,detection_type,zone"),
            ):
                db.execute(
                    f"""DELETE FROM {table} WHERE ({key}) IN (
                        SELECT {key} FROM {table} WHERE {column} < ? ORDER BY {column} LIMIT 1000
                    )""",
                    (lower,),
                )
            db.execute("DELETE FROM daily WHERE day < ?", (cutoff.date().isoformat(),))
            for ac in aircraft:
                ts = ac.timestamp.astimezone(UTC)
                stamp = ts.timestamp()
                if not ac.icao or not lower <= stamp <= upper:
                    continue
                identity = (ac.callsign, ac.registration, ac.aircraft_type)
                inserted = db.execute(
                    """INSERT INTO observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(icao,timestamp) DO NOTHING""",
                    (
                        ac.icao,
                        stamp,
                        *identity,
                        ac.latitude,
                        ac.longitude,
                        ac.altitude_ft,
                        ac.ground_speed_kt,
                        ac.heading,
                        ac.vertical_rate,
                        ac.source,
                    ),
                )
                if inserted.rowcount:
                    db.execute(
                        _ROLLUP,
                        (
                            ts.date().isoformat(),
                            ac.icao,
                            stamp,
                            stamp,
                            *identity,
                            ac.altitude_ft,
                            ac.altitude_ft,
                            ac.ground_speed_kt,
                        ),
                    )
            db.executemany(
                """INSERT INTO detections VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT DO NOTHING""",
                (
                    (
                        d.icao,
                        d.last_seen.timestamp(),
                        d.detection_type,
                        d.confidence,
                        d.latitude,
                        d.longitude,
                        json.dumps(d.to_dict(), default=str),
                        d.geofence_name or "",
                    )
                    for d in detections
                    if d.icao and lower <= d.last_seen.timestamp() <= upper
                ),
            )

    def replay(
        self, icao: str, start: datetime, end: datetime, event_limit: int
    ) -> tuple[list[TrackPoint], list[dict[str, Any]]]:
        args = (icao, start.timestamp(), end.timestamp())
        with self.reader() as db:
            rows = db.execute(
                """SELECT latitude, longitude, altitude_ft, ground_speed_kt, heading, timestamp
                   FROM observations WHERE icao=? AND timestamp BETWEEN ? AND ?
                   AND latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180
                   ORDER BY timestamp DESC LIMIT 86401""",
                args,
            )
            points = [
                TrackPoint.from_dict(dict(r, timestamp=datetime.fromtimestamp(r["timestamp"], UTC)))
                for r in rows
            ]
            events = db.execute(
                """SELECT last_seen, detection_type, confidence, latitude, longitude
                   FROM detections WHERE icao=? AND last_seen BETWEEN ? AND ?
                   ORDER BY last_seen DESC LIMIT ?""",
                (*args, event_limit),
            )
            return points, [
                dict(r, last_seen=datetime.fromtimestamp(r["last_seen"], UTC)) for r in events
            ]


def snapshot(source: Path, destination: Path) -> None:
    """Back up a live WAL database or restore to a fresh path, never overwriting."""
    for suffix in ("", "-wal", "-shm", "-journal"):
        if os.path.lexists(f"{destination}{suffix}"):
            raise FileExistsError(f"Destination or SQLite sidecar exists: {destination}{suffix}")
    staging = destination.with_name(f".{destination.name}.{uuid4().hex}")
    with closing(_connect(source, "ro")) as db:
        _version(db)
        staging.touch(mode=0o600, exist_ok=False)
        try:
            with closing(_connect(staging, "rw")) as target:
                db.backup(target, pages=512)
                target.execute("PRAGMA journal_mode=DELETE")
                _version(target)
                if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("History integrity check failed")
            os.link(staging, destination)
        finally:
            staging.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=snapshot.__doc__)
    parser.add_argument("operation", choices=("backup", "restore"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        snapshot(args.source, args.destination)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
