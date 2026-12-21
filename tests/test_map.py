from __future__ import annotations

import asyncio
import json
import logging
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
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
from airwatch.web.stream import register_stream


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
        scripts = ["leaflet.js", "/assets/replay.js", "/assets/insights.js", "/assets/dashboard.js"]
        positions = [index.text.index(script) for script in scripts]
        assert positions == sorted(positions)
        assert index.text.index("/assets/feed.js") < positions[-1]
        assert client.get("/assets/feed.js").status_code == 200
        for script in scripts[1:]:
            style = script.removesuffix(".js") + ".css"
            assert style in index.text
            assert client.get(style).status_code == 200
            assert client.get(script).status_code == 200
        assert client.get("/assets/map_app.py").status_code == 404

        assert client.get("/healthz").json()["status"] == "ok"

        state = client.get("/api/state").json()
        assert state["refresh_seconds"] == 3
        assert state["mode"] == "simulation"
        assert state["feed_status"] == "live"
        assert datetime.fromisoformat(state["last_poll"])
        assert datetime.fromisoformat(state["now"])
        assert isinstance(state["geofences"], list)
        assert isinstance(state["aircraft"], list)
        assert isinstance(state["detections"], list)
        assert [g["name"] for g in state["geofences"]] == ["Home"]
        assert state["geofences"][0]["radius_miles"] == 25
        assert state["aircraft"]  # mock synthetic provider yields positioned aircraft
        ac = state["aircraft"][0]
        assert datetime.fromisoformat(ac["timestamp"])
        assert {"icao", "lat", "lon", "heading"} <= set(ac)
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_map_stream_shares_snapshots_and_sends_heartbeats_when_unchanged():
    app = FastAPI()
    config = AirWatchConfig(map=MapConfig(refresh_seconds=1))
    collect = AsyncMock(
        side_effect=[
            {"now": "first", "aircraft": []},
            {"now": "second", "aircraft": []},
            {"now": "third", "aircraft": [{"icao": "abc123"}]},
        ]
    )
    register_stream(app, AsyncMock(), config, collect)
    endpoint = next(r.endpoint for r in app.routes if r.path == "/api/stream")
    first, second = await endpoint(), await endpoint()
    assert first.media_type == "text/event-stream"
    a, b = first.body_iterator, second.body_iterator
    try:
        one, two = await asyncio.gather(anext(a), anext(b))
        assert one == two
        assert json.loads(one.removeprefix("data: "))["now"] == "first"
        assert collect.await_count == 1
        assert (await anext(a)).startswith("event: heartbeat\n")
        fresh = (await endpoint()).body_iterator
        assert json.loads((await anext(fresh)).removeprefix("data: "))["now"] == "second"
        await fresh.aclose()
        updated = await anext(a)
        assert json.loads(updated.removeprefix("data: "))["aircraft"] == [{"icao": "abc123"}]
        assert collect.await_count == 3
    finally:
        await a.aclose()
        await b.aclose()


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for trajectory test")
def test_browser_projects_from_original_fix_only_for_fresh_known_tracks():
    script = Path(__file__).parents[1] / "airwatch" / "web" / "trajectory.js"
    subprocess.run(
        ["node", "-e", """
        const assert = require('node:assert/strict');
        global.window = global;
        require(process.argv[1]);
        const t = new Date(0).toISOString();
        const ac = Object.freeze({lat:0, lon:0, timestamp:t, ingested_at:t,
                                  heading:90, ground_speed_kt:360});
        const p = projectFix(ac, 5000);
        assert.ok(Math.abs(p.lat) < 1e-8);
        assert.ok(Math.abs(p.lon * 111195 - 926) < 0.1);
        assert.ok(projectFix({...ac, lon:179.999}, 5000).lon < -179);
        assert.ok(projectFix({...ac, heading:0}, 5000).lat > 0);
        for (const invalid of [{heading:null}, {ground_speed_kt:0}, {ingested_at:null}]) {
          const fix = {...ac, ...invalid};
          assert.equal(projectFix(fix, 5000), fix);
        }
        assert.equal(projectFix(ac, 10001), ac);
        assert.equal(projectFix(ac, -100), ac);
        """, str(script)],
        check=True,
    )


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for feed client test")
def test_map_browser_stream_falls_back_once_and_retains_last_good_state():
    feed = Path(__file__).parents[1] / "airwatch" / "web" / "feed.js"
    subprocess.run(
        [
            "node",
            "-e",
            """
        const assert = require('node:assert/strict');
        global.window = global;
        const timers = new Map();
        global.setTimeout = (fn, ms) => { timers.set(fn, ms); return fn; };
        global.clearTimeout = fn => timers.delete(fn);
        let source, polls = 0;
        global.EventSource = class {
          constructor(url) { assert.equal(url, '/api/stream'); source = this; }
          addEventListener(event, fn) { this[event] = fn; }
          close() { this.closed = true; }
        };
        const valid = {mode:'live', feed_status:'waiting', now:new Date().toISOString(),
                       last_poll:null, refresh_seconds:3, geofences:[], aircraft:[], detections:[]};
        global.fetch = async (url, options) => {
          assert.equal(url, '/api/state');
          assert.ok(options.signal);
          assert.ok(source.closed);
          polls++;
          return {ok:true, json:async () => polls === 1 ? {...valid, aircraft:null} : valid};
        };
        require(process.argv[1]);
        const updates = [], errors = [];
        airwatchFeed.start(data => updates.push(data), error => errors.push(error));
        source.onmessage({data: JSON.stringify(valid)});
        source.heartbeat();
        assert.equal(polls, 0);
        assert.equal(timers.size, 1);
        source.onmessage({data: '{}'});
        source.onerror();
        setImmediate(async () => {
          assert.equal(polls, 1);
          assert.deepEqual(updates, [valid]);
          assert.deepEqual(errors, ['invalid response', 'invalid response']);
          assert.deepEqual([...timers.values()], [3000]);
          await [...timers.keys()][0]();
          assert.equal(updates.length, 2);
        });
        """,
            str(feed),
        ],
        check=True,
        timeout=10,
    )
