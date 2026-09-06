from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from airwatch import main
from airwatch.builder import build_engine
from airwatch.config import AirWatchConfig, MapConfig
from airwatch.geo import Geofence
from airwatch.web import (
    BindHostResolutionError,
    create_map_app,
    interface_ipv4,
    netutil,
    resolve_bind_host,
)


def test_resolve_bind_host_passthrough_for_explicit_address():
    assert resolve_bind_host("0.0.0.0") == "0.0.0.0"
    assert resolve_bind_host("127.0.0.1") == "127.0.0.1"
    assert resolve_bind_host("map.internal") == "map.internal"


@pytest.mark.parametrize("host", ["tailscale", "tailnet", "  TaIlScAlE  "])
def test_resolve_bind_host_tailnet_fails_closed(monkeypatch, host):
    monkeypatch.setattr(netutil, "interface_ipv4", lambda _interface: None)
    with pytest.raises(BindHostResolutionError, match="tailscale0.*concrete bind address"):
        resolve_bind_host(host)


def test_resolve_bind_host_tailnet_uses_resolved_address(monkeypatch):
    monkeypatch.setattr(netutil, "interface_ipv4", lambda _interface: "100.64.0.8")
    assert resolve_bind_host("tailnet") == "100.64.0.8"


def test_interface_ipv4_without_fcntl_does_not_open_socket(monkeypatch):
    monkeypatch.setattr(netutil, "fcntl", None)
    monkeypatch.setattr(
        netutil.socket,
        "socket",
        lambda *_args: pytest.fail("socket should not be opened without fcntl"),
    )
    assert interface_ipv4("tailscale0") is None
    with pytest.raises(BindHostResolutionError):
        resolve_bind_host("tailscale")


@pytest.mark.skipif(sys.platform != "linux", reason="Linux interface ioctl only")
def test_interface_ipv4_loopback_is_localhost():
    assert interface_ipv4("lo") == "127.0.0.1"


@pytest.mark.asyncio
async def test_serve_map_does_not_start_uvicorn_when_tailnet_resolution_fails(
    monkeypatch, caplog
):
    def fail(_host, interface):
        raise BindHostResolutionError(f"tailnet interface {interface!r} is unavailable")

    monkeypatch.setattr("airwatch.web.resolve_bind_host", fail)
    monkeypatch.setitem(
        sys.modules,
        "uvicorn",
        type(
            "ForbiddenUvicorn",
            (),
            {"Server": lambda *_args: pytest.fail("Uvicorn server must not be created")},
        ),
    )
    config = AirWatchConfig(map=MapConfig(host="tailscale", interface="tailscale0"))
    with caplog.at_level(logging.WARNING, logger="airwatch.cli"):
        await main._serve_map(config, object())
    assert "map UI not started" in caplog.text
    assert "tailscale0" in caplog.text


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
        assert datetime.fromisoformat(state["now"])
        assert isinstance(state["geofences"], list)
        assert isinstance(state["aircraft"], list)
        assert isinstance(state["detections"], list)
        assert [g["name"] for g in state["geofences"]] == ["Home"]
        assert state["geofences"][0]["radius_miles"] == 25
        assert state["aircraft"]  # mock synthetic provider yields positioned aircraft
        ac = state["aircraft"][0]
        assert {"icao", "lat", "lon", "heading"} <= set(ac)
    finally:
        await engine.close()


def test_map_browser_polling_bounds_requests_and_retains_last_good_state():
    html = (
        Path(__file__).parents[1] / "airwatch" / "web" / "index.html"
    ).read_text(encoding="utf-8")

    assert "const REQUEST_TIMEOUT_MS = 10000;" in html
    assert "const controller = new AbortController();" in html
    assert "signal: controller.signal" in html
    assert "clearTimeout(requestTimeout);" in html
    assert "setTimeout(tick, refreshMs);" in html
    assert "let lastSuccessfulUpdate = null;" in html
    assert "lastSuccessfulUpdate = new Date(data.now);" in html
    assert "last update ${lastSuccessfulUpdate.toLocaleTimeString()}" in html
    assert "data.geofences || []" not in html
    assert "data.aircraft || []" not in html
    assert "data.detections || []" not in html


def test_map_browser_rejects_failed_or_invalid_snapshots_before_rendering():
    html = (
        Path(__file__).parents[1] / "airwatch" / "web" / "index.html"
    ).read_text(encoding="utf-8")

    validation = html.index("const data = validateState(decoded);")
    rendering = html.index("drawGeofences(data.geofences);")
    assert html.index("if (!res.ok) throw new HttpResponseError(res.status);") < validation
    assert validation < rendering
    assert "Array.isArray(data.geofences)" in html
    assert "Array.isArray(data.aircraft)" in html
    assert "Array.isArray(data.detections)" in html
    assert "Number.isInteger(data.refresh_seconds)" in html
    assert "Number.isNaN(Date.parse(data.now))" in html
    assert "status = 'invalid response';" in html
    assert "status = 'disconnected (request timed out)';" in html
