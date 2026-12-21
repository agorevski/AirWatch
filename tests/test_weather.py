from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from airwatch.geo import Geofence
from airwatch.web import weather


def _app():
    app = FastAPI()
    fence = Geofence("Home", center_lat=48, center_lon=1, radius_miles=10)
    weather.register_weather(app, SimpleNamespace(geofences=[fence]))
    return app


def test_nearby_reports_and_radar(monkeypatch):
    row = dict(icaoId="TEST", lat=48, lon=1, obsTime=123, wspd=0, visib="10+")
    observations = [
        dict(row, icaoId="FAR", lat=49),
        dict(row, icaoId="OTHER", lat=48.3),
        dict(row, icaoId="BAD", lon=None),
        dict(
            row,
            obsTime=124,
            rawOb="METAR TEST",
            rawTaf="TAF TEST",
            clouds=[{"cover": "BKN", "base": 900}],
        ),
        row,
    ]
    frames = [
        {"path": "/v2/radar/abc", "time": 1200},
        {"path": "/v2/radar/def", "time": 600},
        {"path": "https://example.org", "time": 1800},
    ]
    fetch = AsyncMock(side_effect=[observations, {"radar": {"past": frames}}])
    monkeypatch.setattr(weather, "_fetch", fetch)
    with TestClient(_app()) as client:
        data = client.get("/api/weather").json()
        assert client.get("/api/weather?lat=48.01&lon=1").json() == data
        assert client.get("/api/weather?lat=93&lon=1").status_code == 422
        assert client.get("/api/weather?lat=48").status_code == 422
    assert fetch.await_count == 2
    assert fetch.await_args_list[0].kwargs["taf"] == "true"
    assert [s["icaoId"] for s in data["stations"]] == ["TEST", "OTHER"]
    first = data["stations"][0]
    assert first["layers"] == "BKN 900 ft"
    assert first["wspd"] == 0 and first["visib"] == "10+"
    assert first["rawTaf"] == "TAF TEST" and first["rawOb"] == "METAR TEST"
    assert data["frames"] == frames[1::-1]


def test_timeout_isolated_and_cached(monkeypatch):
    fetch = AsyncMock(side_effect=[TimeoutError(), {"radar": {"past": []}}])
    monkeypatch.setattr(weather, "_fetch", fetch)
    with TestClient(_app()) as client:
        data = client.get("/api/weather").json()
        assert data["stations"] is None
        assert data["frames"] == []
        assert client.get("/api/weather").json() == data
    assert fetch.await_count == 2


async def test_airports_across_date_line(monkeypatch):
    fetch = AsyncMock(side_effect=[[], [dict(icaoId="WEST", lat=0, lon=-179.9, obsTime=123)]])
    monkeypatch.setattr(weather, "_fetch", fetch)
    stations = await weather._stations(0, 179.9)
    assert stations[0]["miles"] == 13.8
    assert fetch.await_count == 2
