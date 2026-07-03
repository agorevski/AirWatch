from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from airwatch.builder import build_engine
from airwatch.config import AirWatchConfig, MapConfig
from airwatch.geo import Geofence
from airwatch.web import create_map_app, interface_ipv4, resolve_bind_host


def test_resolve_bind_host_passthrough_for_explicit_address():
    assert resolve_bind_host("0.0.0.0") == "0.0.0.0"
    assert resolve_bind_host("127.0.0.1") == "127.0.0.1"


def test_resolve_bind_host_tailnet_falls_back_when_interface_missing():
    # A bogus interface name cannot resolve, so we must fall back to all-interfaces.
    assert resolve_bind_host("tailscale", interface="definitely-not-an-iface0") == "0.0.0.0"


def test_interface_ipv4_loopback_is_localhost():
    # The loopback interface is always present on Linux CI hosts.
    assert interface_ipv4("lo") == "127.0.0.1"


async def _engine_with_aircraft() -> AirWatchConfig:
    config = AirWatchConfig(
        geofences=[Geofence(name="Home", center_lat=47.6, center_lon=-122.3, radius_miles=25)],
        map=MapConfig(enabled=True, refresh_seconds=3),
    )
    config.provider.type = "mock"
    config.provider.options = {"scenario": "synthetic"}
    engine = await build_engine(
        config, notifier_kind="null", store_backend="memory", use_maps=False
    )
    await engine.ingest()
    return config, engine


@pytest.mark.asyncio
async def test_map_state_endpoint_returns_geofences_and_aircraft():
    config, engine = await _engine_with_aircraft()
    try:
        client = TestClient(create_map_app(engine, config))

        index = client.get("/")
        assert index.status_code == 200
        assert "AirWatch Live Map" in index.text

        assert client.get("/healthz").json()["status"] == "ok"

        state = client.get("/api/state").json()
        assert state["refresh_seconds"] == 3
        assert [g["name"] for g in state["geofences"]] == ["Home"]
        assert state["geofences"][0]["radius_miles"] == 25
        assert state["aircraft"]  # mock synthetic provider yields positioned aircraft
        ac = state["aircraft"][0]
        assert {"icao", "lat", "lon", "heading"} <= set(ac)
    finally:
        await engine.close()
