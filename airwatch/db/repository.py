"""Async PostgreSQL repository for AirWatch."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from airwatch.geo import Geofence
from airwatch.models import Aircraft, Detection


class RepositoryNotReadyError(RuntimeError):
    """Raised when the database lacks required repository capabilities."""

    def __init__(self, missing: Sequence[str]) -> None:
        self.missing = tuple(missing)
        super().__init__(", ".join(self.missing))


class Repository:
    """Asyncpg-backed persistence facade."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    @classmethod
    async def create(cls, dsn: str) -> Repository:
        """Create a repository with an asyncpg connection pool."""
        import asyncpg

        pool = await asyncpg.create_pool(dsn)
        return cls(pool)

    async def init_schema(self) -> None:
        """Apply schema.sql and verify the repository's required capabilities."""
        schema_path = Path(__file__).with_name("schema.sql")
        schema_sql = schema_path.read_text(encoding="utf-8")
        async with self._pool.acquire() as conn:
            await conn.execute(schema_sql)
            await _verify_schema(conn)

    async def close(self) -> None:
        """Close the connection pool."""
        await self._pool.close()

    async def insert_track(self, aircraft: Aircraft) -> None:
        """Insert one aircraft track point."""
        await self._pool.execute(_INSERT_TRACK_SQL, *_aircraft_params(aircraft))

    async def insert_tracks(self, aircraft: Sequence[Aircraft]) -> None:
        """Insert aircraft track points in a batch."""
        if not aircraft:
            return
        await self._pool.executemany(_INSERT_TRACK_SQL, [_aircraft_params(a) for a in aircraft])

    async def insert_detection(self, detection: Detection) -> int:
        """Insert a detection and return its database id."""
        row_id = await self._pool.fetchval(
            """
            INSERT INTO detections (
                aircraft_icao, detection_type, confidence, first_seen, last_seen,
                geofence_name, callsign, registration, lat, lon, altitude_ft,
                title, summary, metadata_json
            )
            VALUES (
                $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14::jsonb
            )
            RETURNING id
            """,
            detection.icao,
            detection.detection_type,
            detection.confidence,
            detection.first_seen,
            detection.last_seen,
            detection.geofence_name,
            detection.callsign,
            detection.registration,
            detection.latitude,
            detection.longitude,
            detection.altitude_ft,
            detection.title,
            detection.summary,
            json.dumps(detection.metadata or {}),
        )
        return int(row_id)

    async def get_detections(
        self,
        limit: int = 100,
        detection_type: str | None = None,
        icao: str | None = None,
        since: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Return recent detections, optionally filtered."""
        clauses: list[str] = []
        args: list[Any] = []
        if detection_type is not None:
            args.append(detection_type)
            clauses.append(f"detection_type = ${len(args)}")
        if icao is not None:
            args.append(icao.strip().lower())
            clauses.append(f"aircraft_icao = ${len(args)}")
        if since is not None:
            args.append(since)
            clauses.append(f"last_seen >= ${len(args)}")

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        args.append(max(1, int(limit)))
        rows = await self._pool.fetch(
            f"""
            SELECT id, aircraft_icao, detection_type, confidence, first_seen, last_seen,
                   geofence_name, callsign, registration, lat, lon, altitude_ft,
                   title, summary, metadata_json, created_at
            FROM detections
            {where}
            ORDER BY last_seen DESC NULLS LAST, id DESC
            LIMIT ${len(args)}
            """,
            *args,
        )
        return [_detection_row_to_dict(row) for row in rows]

    async def get_detection(self, detection_id: int) -> dict[str, Any] | None:
        """Return one detection by id."""
        row = await self._pool.fetchrow(
            """
            SELECT id, aircraft_icao, detection_type, confidence, first_seen, last_seen,
                   geofence_name, callsign, registration, lat, lon, altitude_ft,
                   title, summary, metadata_json, created_at
            FROM detections
            WHERE id = $1
            """,
            detection_id,
        )
        return _detection_row_to_dict(row) if row else None

    async def list_geofences(self) -> list[Geofence]:
        """Return all stored geofences."""
        rows = await self._pool.fetch(
            """
            SELECT id, name, kind, center_lat, center_lon, radius_miles, polygon
            FROM geofences
            ORDER BY name
            """
        )
        return [_geofence_from_row(row) for row in rows]

    async def add_geofence(self, geofence: Geofence) -> int:
        """Insert a geofence and return its database id."""
        polygon_json = json.dumps([list(point) for point in geofence.polygon])
        polygon_geojson = _polygon_geojson(geofence)
        row_id = await self._pool.fetchval(
            """
            INSERT INTO geofences (
                name, kind, center_lat, center_lon, radius_miles, polygon, geom
            )
            VALUES (
                $1, $2, $3, $4, $5, $6::jsonb,
                CASE
                    WHEN $2 = 'radius' AND $3 IS NOT NULL AND $4 IS NOT NULL
                        THEN ST_SetSRID(ST_MakePoint($4, $3), 4326)
                    WHEN $7::text IS NOT NULL
                        THEN ST_SetSRID(ST_GeomFromGeoJSON($7), 4326)
                    ELSE NULL
                END
            )
            RETURNING id
            """,
            geofence.name,
            geofence.kind,
            geofence.center_lat,
            geofence.center_lon,
            geofence.radius_miles,
            polygon_json,
            polygon_geojson,
        )
        return int(row_id)

    async def delete_geofence(self, geofence_id: int) -> bool:
        """Delete a geofence by id."""
        status = await self._pool.execute("DELETE FROM geofences WHERE id = $1", geofence_id)
        return status.endswith(" 1")

    async def get_geofence(self, geofence_id: int) -> Geofence | None:
        """Return one geofence by id."""
        row = await self._pool.fetchrow(
            """
            SELECT id, name, kind, center_lat, center_lon, radius_miles, polygon
            FROM geofences
            WHERE id = $1
            """,
            geofence_id,
        )
        return _geofence_from_row(row) if row else None


_INSERT_TRACK_SQL = """
INSERT INTO aircraft_tracks (
    icao, callsign, registration, lat, lon, altitude_ft, ground_speed,
    heading, vertical_rate, geom, "timestamp"
)
VALUES (
    $1, $2, $3, $4, $5, $6, $7, $8, $9,
    CASE
        WHEN $4 IS NOT NULL AND $5 IS NOT NULL THEN ST_SetSRID(ST_MakePoint($5, $4), 4326)
        ELSE NULL
    END,
    $10
)
"""

_VERIFY_SCHEMA_SQL = """
SELECT
    EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'postgis') AS postgis,
    to_regclass('aircraft_tracks') IS NOT NULL AS aircraft_tracks,
    to_regclass('detections') IS NOT NULL AS detections,
    to_regclass('geofences') IS NOT NULL AS geofences
"""

_REQUIRED_SCHEMA_CAPABILITIES = (
    "postgis",
    "aircraft_tracks",
    "detections",
    "geofences",
)


async def _verify_schema(conn: Any) -> None:
    row = await conn.fetchrow(_VERIFY_SCHEMA_SQL)
    missing = [name for name in _REQUIRED_SCHEMA_CAPABILITIES if not row[name]]
    if missing:
        raise RepositoryNotReadyError(missing)


def _aircraft_params(aircraft: Aircraft) -> tuple[Any, ...]:
    return (
        aircraft.icao,
        aircraft.callsign,
        aircraft.registration,
        aircraft.latitude,
        aircraft.longitude,
        aircraft.altitude_ft,
        aircraft.ground_speed_kt,
        aircraft.heading,
        aircraft.vertical_rate,
        aircraft.timestamp,
    )


def _detection_row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "detection_type": row["detection_type"],
        "icao": row["aircraft_icao"],
        "confidence": row["confidence"],
        "first_seen": row["first_seen"],
        "last_seen": row["last_seen"],
        "geofence_name": row["geofence_name"],
        "callsign": row["callsign"],
        "registration": row["registration"],
        "latitude": row["lat"],
        "longitude": row["lon"],
        "altitude_ft": row["altitude_ft"],
        "title": row["title"],
        "summary": row["summary"],
        "metadata": _json_value(row["metadata_json"], default={}),
        "created_at": row["created_at"],
    }


def _geofence_from_row(row: Any) -> Geofence:
    return Geofence.from_dict(
        {
            "id": row["id"],
            "name": row["name"],
            "kind": row["kind"],
            "center_lat": row["center_lat"],
            "center_lon": row["center_lon"],
            "radius_miles": row["radius_miles"],
            "polygon": _json_value(row["polygon"], default=[]),
        }
    )


def _json_value(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        return json.loads(value)
    return value


def _polygon_geojson(geofence: Geofence) -> str | None:
    if geofence.kind != "polygon" or len(geofence.polygon) < 3:
        return None
    coordinates = [[lon, lat] for lat, lon in geofence.polygon]
    if coordinates[0] != coordinates[-1]:
        coordinates.append(coordinates[0])
    return json.dumps({"type": "Polygon", "coordinates": [coordinates]})
