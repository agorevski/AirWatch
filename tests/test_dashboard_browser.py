"""Optional Playwright integration test; uses the same Leaflet CDN as the dashboard."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from airwatch.cache.memory_store import InMemoryTrackStore
from airwatch.config import AirWatchConfig
from airwatch.engine import DetectionEngine
from airwatch.history import History
from airwatch.models import Aircraft, Detection, utcnow
from airwatch.notifications.base import NullNotifier
from airwatch.web.insights import Insights
from airwatch.web.map_app import create_map_app


def test_mobile_dashboard(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    now = utcnow()
    config = AirWatchConfig()
    config.provider.type = "mock"
    provider = AsyncMock(active_source="mock")
    provider.get_aircraft.return_value = [
        Aircraft(
            icao="abc123",
            latitude=48,
            longitude=lon,
            timestamp=now - timedelta(seconds=s),
            ground_speed_kt=95,
            altitude_ft=4000,
        )
        for lon, s in [(1.1, 60), (1.2, 0)]
    ]
    engine = DetectionEngine(config, provider, InMemoryTrackStore(), [], NullNotifier())
    engine.insights = Insights(tmp_path / "mock.db")
    engine.history = History(tmp_path / "mock-history.db")
    asyncio.run(engine.process_once())
    engine.recent_detections.append(
        Detection("orbit", "abc123", 85, now, now, latitude=48, longitude=1.2, summary="Two orbits")
    )
    errors = []
    with TestClient(create_map_app(engine, config)) as client, playwright.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
        )
        page.on("pageerror", lambda error: errors.append(str(error)))
        # TestClient buffers responses, so exercise the non-streaming fallback here.
        page.add_init_script("delete window.EventSource")

        def serve(route):
            response = client.get(route.request.url.replace("http://testserver", ""))
            route.fulfill(
                status=response.status_code,
                body=response.content,
                content_type=response.headers["content-type"],
            )

        page.route("http://testserver/**", serve)
        page.route("**/*.png", lambda route: route.abort())
        page.goto("http://testserver/", wait_until="domcontentloaded")
        page.wait_for_selector(".det summary", timeout=30000)
        page.set_default_timeout(10000)
        page.locator("#radar-modes").get_by_text("Radar", exact=True).tap()
        assert page.locator("#radar").is_visible()
        page.locator("#radar-modes").get_by_text("Map", exact=True).tap()
        page.locator(".det summary").click()
        assert "Two orbits" in page.locator(".det").inner_text()
        page.get_by_text("Useful", exact=True).click()
        page.get_by_text("Replay", exact=True).click()
        page.locator("#rp-play").click()
        assert page.locator("#replay svg").count() >= 1
        assert page.locator("#replay").evaluate("el => el.scrollWidth <= el.clientWidth")
        page.locator("#rp-close").click()
        if not page.locator("#panel").is_visible():
            page.locator("#toggle").click()
        page.locator('[aria-controls="traffic"]').click()
        page.select_option("#altitude", "high")
        assert not page.locator("#flights button").count()
        page.select_option("#altitude", "low")
        assert page.locator("#flights button").count() == 1
        page.locator("#insights-tab").click()
        page.locator("#ins-heat").click()
        page.locator('[data-range="weekly"]').click()
        assert page.locator("#ins-chart button").count() == 4
        page.locator("#sky-tab").tap()
        page.wait_for_function(
            "document.querySelector('#sky').innerText.toLowerCase().includes('abc123')"
        )
        page.set_viewport_size({"width": 844, "height": 390})
        page.locator('[aria-controls="settings"]').tap()
        assert page.locator("#theme").is_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors
        browser.close()
