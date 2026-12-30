from __future__ import annotations

import pytest

from airwatch.db.repository import Repository, RepositoryNotReadyError


class FakeConnection:
    def __init__(self, readiness=None, *, fetchrow_error: Exception | None = None):
        self.readiness = readiness
        self.fetchrow_error = fetchrow_error
        self.events: list[tuple[str, str]] = []

    async def execute(self, sql: str):
        self.events.append(("execute", sql))

    async def fetchrow(self, sql: str):
        self.events.append(("fetchrow", sql))
        if self.fetchrow_error is not None:
            raise self.fetchrow_error
        return self.readiness


class AcquireContext:
    def __init__(self, connection: FakeConnection):
        self.connection = connection

    async def __aenter__(self):
        return self.connection

    async def __aexit__(self, exc_type, exc, traceback):
        return False


class FakePool:
    def __init__(self, connection: FakeConnection):
        self.connection = connection
        self.acquire_calls = 0

    def acquire(self):
        self.acquire_calls += 1
        return AcquireContext(self.connection)


def _readiness(**overrides):
    values = {
        "postgis": True,
        "aircraft_tracks": True,
        "detections": True,
        "geofences": True,
    }
    values.update(overrides)
    return values


async def test_init_schema_executes_then_verifies_on_same_connection():
    connection = FakeConnection(_readiness())
    repository = Repository(FakePool(connection))

    await repository.init_schema()

    assert [event for event, _ in connection.events] == ["execute", "fetchrow"]
    readiness_sql = connection.events[1][1]
    assert "pg_extension" in readiness_sql
    assert "to_regclass('aircraft_tracks')" in readiness_sql
    assert "to_regclass('detections')" in readiness_sql
    assert "to_regclass('geofences')" in readiness_sql


async def test_init_schema_rejects_missing_postgis_and_spatial_tables():
    connection = FakeConnection(_readiness(postgis=False, aircraft_tracks=False, geofences=False))
    repository = Repository(FakePool(connection))

    with pytest.raises(RepositoryNotReadyError) as exc_info:
        await repository.init_schema()

    assert exc_info.value.missing == ("postgis", "aircraft_tracks", "geofences")
    assert str(exc_info.value) == "postgis, aircraft_tracks, geofences"


async def test_init_schema_rejects_one_missing_required_table():
    connection = FakeConnection(_readiness(detections=False))
    repository = Repository(FakePool(connection))

    with pytest.raises(RepositoryNotReadyError) as exc_info:
        await repository.init_schema()

    assert exc_info.value.missing == ("detections",)


async def test_init_schema_does_not_require_timescaledb():
    connection = FakeConnection(_readiness())
    repository = Repository(FakePool(connection))

    await repository.init_schema()

    assert "timescaledb" not in connection.events[1][1].lower()


async def test_init_schema_propagates_readiness_query_database_error():
    database_error = RuntimeError("readiness query failed")
    connection = FakeConnection(fetchrow_error=database_error)
    repository = Repository(FakePool(connection))

    with pytest.raises(RuntimeError, match="readiness query failed") as exc_info:
        await repository.init_schema()

    assert exc_info.value is database_error


async def test_schema_index_matches_recent_detections_order_and_drops_superseded():
    connection = FakeConnection(_readiness())
    await Repository(FakePool(connection)).init_schema()
    schema = " ".join(connection.events[0][1].split())

    class RecordingPool:
        sql = ""

        async def fetch(self, sql, *args):
            self.sql = " ".join(sql.split())
            return []

    pool = RecordingPool()
    await Repository(pool).get_detections()
    order = pool.sql.split("ORDER BY ")[1].split(" LIMIT")[0]

    create = f"CREATE INDEX IF NOT EXISTS detections_last_seen_id_idx ON detections ({order});"
    assert create in schema
    for name in ("detections_last_seen_idx", "detections_aircraft_icao_idx"):
        assert f"INDEX IF NOT EXISTS {name} " not in schema
        assert schema.index(f"DROP INDEX IF EXISTS {name};") > schema.index(create)
