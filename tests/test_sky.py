import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from airwatch.cache.memory_store import InMemoryTrackStore
from airwatch.history import History
from airwatch.models import Aircraft, Detection, utcnow
from airwatch.web.sky import register_sky


@pytest.fixture
def sky(tmp_path):
    return SimpleNamespace(
        config=SimpleNamespace(enrichment={}),
        history=History(tmp_path / "history.db"),
        store=InMemoryTrackStore(),
    )


def client_for(engine):
    app = FastAPI()
    register_sky(app, engine)
    return TestClient(app)


def test_collection_counts_addresses_not_days_or_observations(sky):
    now = utcnow()
    old = now - timedelta(days=2)
    ac = Aircraft("abc123", timestamp=old, altitude_ft=7000, ground_speed_kt=99)
    sky.history.record(
        [
            ac,
            ac,
            Aircraft(
                "abc123",
                timestamp=now,
                callsign="UAL123",
                registration="N123",
                aircraft_type="B738",
            ),
            Aircraft("def456", timestamp=now, altitude_ft=0, ground_speed_kt=100),
        ],
        [Detection("orbit", "abc123", 85, old, old)],
    )
    with client_for(sky) as client:
        data = client.get("/api/sky?q=united").json()
        assert data["total"] == 2 and data["matches"] == 1
        assert data["aircraft"][0]["days"] == data["aircraft"][0]["samples"] == 2
        assert data["stats"]["registration"]["top"] == [["N123", 1]]
        assert data["stats"]["country"]["top"] == [["United States", 1]]
        assert data["stats"]["operator"]["unknown"] == 1
        assert data["records"]["altitude"] == {"icao": "abc123", "value": 7000}
        assert data["records"]["speed"] == {"icao": "def456", "value": 100}
        assert [day["samples"] for day in data["daily"]] == [2, 1]
        profile = client.get("/api/sky/ABC123").json()
        assert profile["inferred"] == ["country", "operator"]
        assert profile["totals"]["first_seen"] == old.timestamp()
        assert profile["daily"][0]["last_seen"] == now.timestamp()
        assert profile["detections"][0]["detection_type"] == "orbit"
        assert client.get("/api/sky?offset=-1").status_code == 422
        assert client.get("/api/sky/invalid!").status_code == 422


def test_catalog_only_serves_credited_local_photos(sky):
    path = sky.history.path.with_name("catalog.json")
    sky.config.enrichment["sky_catalog"] = str(path)
    entry = dict(credit="Photographer", license="CC BY", photo="plane.jpg", model="Example")
    path.write_text(
        json.dumps(
            {
                "ABC123": entry,
                "unlicensed": dict(entry, license=""),
                "escape": dict(entry, photo="../plane.jpg"),
                "remote": dict(entry, photo="https://example.org/plane.jpg"),
                "link": dict(entry, photo="link.jpg"),
            }
        )
    )
    photo = path.with_name("plane.jpg")
    photo.write_bytes(b"local image")
    path.with_name("link.jpg").symlink_to(photo)
    sky.history.record([Aircraft("abc123", aircraft_type="B738")], [])
    with client_for(sky) as client:
        assert client.get("/api/sky/abc123").json()["photo"]["credit"] == "Photographer"
        assert client.get("/api/sky").json()["stats"]["model"]["top"] == [["Example", 1]]
        assert client.get("/api/sky/abc123/photo").content == b"local image"
        for key in ("unlicensed", "escape", "remote", "link"):
            assert client.get(f"/api/sky/{key}/photo").status_code == 404


async def test_profile_without_archive_uses_cached_enrichment(sky):
    sky.history = None
    await sky.store.add_aircraft(Aircraft("123abc", aircraft_type="R44", latitude=0, longitude=0))
    with client_for(sky) as client:
        assert client.get("/api/sky").json() == {"enabled": False}
        data = client.get("/api/sky/123abc").json()
        assert data["categories"] == ["helicopter"]
        assert data["totals"] is None
        assert data["country"] is data["operator"] is None


def test_profile_follow_replay_and_private_notes(sky):
    playwright = pytest.importorskip("playwright.sync_api")
    now = utcnow()
    sky.history.record([Aircraft("abc123", timestamp=now, latitude=0, longitude=1)], [])
    with client_for(sky) as client, playwright.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(5000)
        requests = []

        def serve(route):
            url = route.request.url
            requests.append(url)
            if url == "http://testserver/":
                route.fulfill(
                    content_type="text/html",
                    body="""
                    <button id="fit"></button><aside id="panel">
                    <button aria-controls="sky">My Sky</button><section id="sky"></section>
                    </aside><div id="replay" hidden></div>""",
                )
            else:
                response = client.get(url.removeprefix("http://testserver"))
                route.fulfill(json=response.json(), status=response.status_code)

        page.route("**/*", serve)
        page.goto("http://testserver/")
        page.add_script_tag(path=Path("airwatch/web/sky.js"))
        page.evaluate("""() => {
            window.showTrack = (...args) => window.track = args;
            initSky({on(){}, getContainer(){return {clientHeight:600}},
                getCenter(){return {lat:0,lng:0}}, distance(){return 1852},
                panTo(p){window.pos=p}, closePopup(){}});
            window.state = {mode:'live', feed_status:'live', geofences:[],
                aircraft:[{icao:'abc123',lat:0,lon:1,timestamp:'2025-01-01'}]};
            updateSky(state);
        }""")
        page.get_by_text("Browse aircraft", exact=False).click()
        page.locator("#sky-collection details button").first.click()
        page.locator("#sky-favorite").click()
        page.locator("#sky-note").fill("private note")
        page.locator("#sky-follow").click()
        assert "90° true" in page.locator("#sky-live").inner_text()
        page.evaluate("state.aircraft[0].lon = 2; updateSky(state)")
        assert page.evaluate("pos") == [0, 2]
        page.locator("#sky-details button").click()
        assert page.evaluate("track[0]") == "abc123"
        assert abs(page.evaluate("Date.parse(track[1])") - now.timestamp() * 1000) < 1
        page.locator("#sky-back").click()
        page.locator("#sky-saved button").click()
        assert page.locator("#sky-note").input_value() == "private note"
        assert "private note" in page.evaluate("localStorage.getItem('airwatch.sky.v1.live')")
        assert all(
            url.startswith("http://testserver/") and "private" not in url for url in requests
        )
        browser.close()


def test_stalled_request_times_out_and_can_be_retried():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(5000)
        page.clock.install()
        page.set_content("""
            <button id="fit"></button><aside id="panel">
            <button aria-controls="sky">My Sky</button><section id="sky"></section></aside>""")
        page.evaluate("""() => {
            window.fetch = (url, {signal}) => new Promise((_, reject) =>
                signal.addEventListener('abort', () => reject(signal.reason)));
        }""")
        page.add_script_tag(path=Path("airwatch/web/sky.js"))
        page.evaluate("initSky({on(){}})")
        page.get_by_text("My Sky").click()
        content = page.locator("#sky-collection")
        assert content.inner_text() == "Loading…"
        page.clock.run_for(15000)
        assert "History unavailable." in content.inner_text()
        page.evaluate("window.fetch = async () => ({ok: true, json: async () => ({enabled: false})})")
        content.get_by_text("Retry").click()
        content.get_by_text("History is disabled", exact=False).wait_for()
        page.clock.run_for(15000)
        assert "History is disabled" in content.inner_text()
        browser.close()
