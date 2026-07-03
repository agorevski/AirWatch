from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from airwatch.api.app import create_app
from airwatch.geo import Geofence


class FakeRepository:
    def __init__(self):
        self.geofences: dict[int, Geofence] = {}
        self.next_id = 1
        self.detections = [
            {
                "id": 1,
                "detection_type": "hover",
                "icao": "abc123",
                "confidence": 80,
                "first_seen": datetime(2026, 1, 1, tzinfo=UTC),
                "last_seen": datetime(2026, 1, 1, 0, 30, tzinfo=UTC),
                "geofence_name": "Home",
                "callsign": "TEST1",
                "registration": "N123AW",
                "latitude": 47.61,
                "longitude": -122.33,
                "altitude_ft": 1000,
                "title": "Hover",
                "summary": "Hovering",
                "metadata": {"duration_minutes": 30},
            }
        ]

    async def list_geofences(self) -> list[Geofence]:
        return list(self.geofences.values())

    async def add_geofence(self, geofence: Geofence) -> int:
        geofence.id = self.next_id
        self.geofences[self.next_id] = geofence
        self.next_id += 1
        return geofence.id

    async def delete_geofence(self, id: int) -> bool:
        return self.geofences.pop(id, None) is not None

    async def get_detections(self, limit: int, detection_type: str | None, icao: str | None, since: datetime | None) -> list[dict[str, Any]]:
        rows = self.detections
        if detection_type:
            rows = [row for row in rows if row["detection_type"] == detection_type]
        if icao:
            rows = [row for row in rows if row["icao"] == icao.lower()]
        if since:
            rows = [row for row in rows if row["last_seen"] >= since]
        return rows[:limit]

    async def get_detection(self, id: int) -> dict[str, Any] | None:
        return next((row for row in self.detections if row["id"] == id), None)


def test_health_returns_ok_without_repository():
    client = TestClient(create_app())
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_geofences_post_get_delete_round_trip():
    repo = FakeRepository()
    client = TestClient(create_app(repository=repo))

    created = client.post(
        "/geofences",
        json={"name": "Home", "center_lat": 47.61, "center_lon": -122.33, "radius_miles": 5},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["id"] == 1
    assert body["kind"] == "radius"

    listed = client.get("/geofences")
    assert listed.status_code == 200
    assert listed.json()[0]["name"] == "Home"

    deleted = client.delete("/geofences/1")
    assert deleted.status_code == 204
    assert client.get("/geofences").json() == []
    assert client.delete("/geofences/1").status_code == 404


def test_detections_list_and_get_404():
    repo = FakeRepository()
    client = TestClient(create_app(repository=repo))

    response = client.get("/detections?type=hover")
    assert response.status_code == 200
    assert response.json()[0]["icao"] == "abc123"

    detail = client.get("/detections/1")
    assert detail.status_code == 200
    assert detail.json()["metadata"]["duration_minutes"] == 30
    assert client.get("/detections/999").status_code == 404
