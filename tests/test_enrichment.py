from __future__ import annotations

import asyncio
import logging
import threading

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from airwatch.config import config_from_dict
from airwatch.enrichment import EnrichmentService, Whitelist, classify
from airwatch.enrichment import faa as faa_module
from airwatch.enrichment import opensky as opensky_module
from airwatch.enrichment import service as service_module
from airwatch.enrichment.faa import FaaRegistry
from airwatch.enrichment.opensky import OpenSkyClient
from airwatch.models import Aircraft


def test_classify_helicopter_and_medevac_callsign():
    helicopter = Aircraft(icao="abc123", aircraft_type="B407")
    medevac = Aircraft(icao="def456", callsign="LIFEGUARD7")
    assert "helicopter" in classify(helicopter)
    assert "medevac" in classify(medevac)


def test_whitelist_is_benign_by_registration_and_icao_and_add_remove():
    whitelist = Whitelist(["ABC123", "N-911 LF"])
    assert whitelist.is_benign(Aircraft(icao="abc123"))
    assert whitelist.is_benign(Aircraft(icao="def456", registration="N911LF"))

    whitelist.add("DEF456")
    assert whitelist.is_benign(Aircraft(icao="def456"))
    whitelist.remove("DEF456")
    assert not whitelist.is_benign(Aircraft(icao="def456"))


async def test_enrichment_service_from_config_all_disabled_returns_aircraft_unchanged():
    cfg = config_from_dict({"enrichment": {"faa": {"enabled": False}, "opensky": {"enabled": False}}})
    service = EnrichmentService.from_config(cfg)
    aircraft = Aircraft(icao="abc123", callsign="TEST")
    result = await service.enrich(aircraft)
    assert result is aircraft
    assert result.registration is None
    assert service.categories(Aircraft(icao="x", aircraft_type="B407")) == {"helicopter"}


class FakeClock:
    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value


class FakeResponse:
    def __init__(self, status=200, payload=None, *, headers=None, json_error=None):
        self.status = status
        self.payload = payload
        self.headers = headers or {}
        self.json_error = json_error

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def json(self, content_type=None):
        if self.json_error:
            raise self.json_error
        return self.payload


class FakeRequest:
    def __init__(self, result):
        self.result = result

    async def __aenter__(self):
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result

    async def __aexit__(self, exc_type, exc, traceback):
        return False


class FakeSession:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = 0

    def get(self, url):
        self.calls += 1
        return FakeRequest(self.results.pop(0))


async def test_enrichment_recovers_through_both_non_sliding_cache_layers():
    clock = FakeClock()
    session = FakeSession(
        TimeoutError("temporary"),
        FakeResponse(200, {"registration": "N123AW", "typecode": "B407"}),
    )
    opensky = OpenSkyClient(session=session, clock=clock)
    service = EnrichmentService(opensky=opensky, clock=clock)
    aircraft = Aircraft(icao="abc123")

    assert await service.enrich(aircraft) is aircraft
    assert aircraft.registration is None
    for value in range(10, 60, 10):
        clock.value = value
        await service.enrich(aircraft)
    assert session.calls == 1

    clock.value = 60
    await service.enrich(aircraft)
    assert session.calls == 2
    assert aircraft.registration == "N123AW"
    assert aircraft.aircraft_type == "B407"


async def test_opensky_404_and_retry_after_deadlines_allow_later_recovery():
    clock = FakeClock()
    not_found_session = FakeSession(
        FakeResponse(404),
        FakeResponse(200, {"registration": "N404OK"}),
    )
    client = OpenSkyClient(session=not_found_session, clock=clock)
    assert await client.lookup("abc123") is None
    clock.value = 299
    assert await client.lookup("abc123") is None
    assert not_found_session.calls == 1
    clock.value = 300
    assert await client.lookup("abc123") == {"registration": "N404OK"}

    clock.value = 0
    limited_session = FakeSession(
        FakeResponse(429, headers={"Retry-After": "120"}),
        FakeResponse(200, {"typecode": "C172"}),
    )
    client = OpenSkyClient(session=limited_session, clock=clock)
    assert await client.lookup("def456") is None
    clock.value = 119
    assert await client.lookup("def456") is None
    assert limited_session.calls == 1
    clock.value = 120
    assert await client.lookup("def456") == {"type": "C172"}


async def test_service_expiry_does_not_bypass_opensky_not_found_deadline():
    clock = FakeClock()
    session = FakeSession(
        FakeResponse(404),
        FakeResponse(200, {"registration": "NFOUND"}),
    )
    service = EnrichmentService(
        opensky=OpenSkyClient(session=session, clock=clock),
        clock=clock,
    )
    aircraft = Aircraft(icao="abc123")

    await service.enrich(aircraft)
    for value in (60, 120, 180, 240):
        clock.value = value
        await service.enrich(aircraft)
    assert session.calls == 1
    assert aircraft.registration is None

    clock.value = 300
    await service.enrich(aircraft)
    assert session.calls == 2
    assert aircraft.registration == "NFOUND"


@pytest.mark.parametrize(
    "failure",
    [
        FakeResponse(200, json_error=ValueError("bad json")),
        FakeResponse(200, payload=["unsupported"]),
        FakeResponse(200, payload={"registration": {"unsupported": "shape"}}),
        FakeResponse(500),
        FakeResponse(429, headers={"Retry-After": "invalid"}),
    ],
)
async def test_opensky_unavailable_results_retry_after_default_delay(failure):
    clock = FakeClock()
    session = FakeSession(failure, FakeResponse(200, {"registration": "NRECOVER"}))
    client = OpenSkyClient(session=session, clock=clock)
    assert await client.lookup("abc123") is None
    clock.value = 59
    assert await client.lookup("abc123") is None
    assert session.calls == 1
    clock.value = 60
    assert await client.lookup("abc123") == {"registration": "NRECOVER"}


async def test_enrichment_partial_cache_recovers_without_overwriting_existing_fields():
    clock = FakeClock()
    session = FakeSession(
        TimeoutError("temporary"),
        FakeResponse(200, {"registration": "REMOTE2", "typecode": "B407"}),
    )
    service = EnrichmentService(
        opensky=OpenSkyClient(session=session, clock=clock),
        clock=clock,
    )
    aircraft = Aircraft(icao="abc123", registration="KEEP")
    await service.enrich(aircraft)
    assert aircraft.registration == "KEEP"
    assert aircraft.aircraft_type is None

    clock.value = 60
    await service.enrich(aircraft)
    assert aircraft.registration == "KEEP"
    assert aircraft.aircraft_type == "B407"

    metadata = await service.opensky.lookup("abc123")
    metadata["type"] = "MUTATED"
    assert (await service.opensky.lookup("abc123"))["type"] == "B407"


async def test_opensky_disabled_makes_no_request_and_cancellation_propagates():
    session = FakeSession(FakeResponse(200, {"registration": "NOPE"}))
    assert await OpenSkyClient(enabled=False, session=session).lookup("abc123") is None
    assert session.calls == 0

    cancelling = OpenSkyClient(session=FakeSession(asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        await cancelling.lookup("abc123")


@pytest.mark.parametrize(
    ("failure", "cooldown"),
    [
        (FakeResponse(429, headers={"Retry-After": "120"}), 120),
        (FakeResponse(429), 60),
        (FakeResponse(429, headers={"Retry-After": "9" * 400}), 86_400),
        (FakeResponse(503), 60),
        (TimeoutError("slow"), 60),
        (aiohttp.ClientConnectionError("down"), 60),
    ],
)
async def test_opensky_outage_pauses_all_aircraft_then_recovers(failure, cooldown):
    clock = FakeClock()
    session = FakeSession(
        FakeResponse(200, {"registration": "NCACHED"}),
        failure,
        FakeResponse(200, {"registration": "NSECOND"}),
        FakeResponse(200, {"registration": "NFIRST"}),
    )
    service = EnrichmentService(opensky=OpenSkyClient(session=session, clock=clock), clock=clock)
    assert await service.opensky.lookup("cached") == {"registration": "NCACHED"}
    first, second = Aircraft(icao="aaaaaa"), Aircraft(icao="bbbbbb")

    await service.enrich(first)
    clock.value = cooldown - 1
    await service.enrich(second)
    assert session.calls == 2
    assert second.registration is None
    assert await service.opensky.lookup("cached") == {"registration": "NCACHED"}

    # Neither cache layer may remember the skipped aircraft as unknown.
    clock.value = cooldown
    await service.enrich(second)
    await service.enrich(first)
    assert (second.registration, first.registration) == ("NSECOND", "NFIRST")


@pytest.mark.parametrize(
    "failure",
    [
        FakeResponse(404),
        FakeResponse(400),
        FakeResponse(200, json_error=ValueError("bad json")),
        FakeResponse(200, payload=["unsupported"]),
        FakeResponse(200, payload={"registration": {"unsupported": "shape"}}),
    ],
)
async def test_opensky_single_record_failure_does_not_pause_other_aircraft(failure):
    session = FakeSession(failure, FakeResponse(200, {"registration": "NOTHER"}))
    client = OpenSkyClient(session=session, clock=FakeClock())
    assert await client.lookup("aaaaaa") is None
    assert await client.lookup("bbbbbb") == {"registration": "NOTHER"}


async def test_opensky_aircraft_that_always_fails_does_not_starve_others():
    clock = FakeClock()
    session = FakeSession(
        FakeResponse(500), FakeResponse(500), FakeResponse(200, {"registration": "NOTHER"})
    )
    client = OpenSkyClient(session=session, clock=clock)
    for value in (0, 60, 120):
        clock.value = value
        await client.lookup("aaaaaa")
        other = await client.lookup("bbbbbb")
    assert other == {"registration": "NOTHER"}


async def test_opensky_reuses_owned_session_and_service_close_is_idempotent():
    peers = set()

    async def handler(request):
        peers.add(request.transport.get_extra_info("peername"))
        return web.json_response({"registration": "N1"})

    app = web.Application()
    app.router.add_get("/{icao}", handler)
    async with TestServer(app) as server:
        client = OpenSkyClient(base_url=str(server.make_url("/")))
        service = EnrichmentService(opensky=client)
        assert client._owned_session is None
        assert await client.lookup("aaaaaa") == {"registration": "N1"}
        session = client._owned_session
        assert await client.lookup("bbbbbb") == {"registration": "N1"}
        assert client._owned_session is session
        assert len(peers) == 1

        await service.close()
        await service.close()
        assert session.closed
        assert await client.lookup("cccccc") is None
        assert client._owned_session is None


async def test_opensky_close_leaves_injected_session_open():
    async with aiohttp.ClientSession() as session:
        await OpenSkyClient(session=session).close()
        assert not session.closed


async def test_enrichment_caches_evict_oldest_entries(monkeypatch):
    monkeypatch.setattr(opensky_module, "_MAX_CACHE_ENTRIES", 2)
    monkeypatch.setattr(service_module, "_MAX_CACHE_ENTRIES", 2)
    session = FakeSession(*(FakeResponse(200, {"registration": f"N{i}"}) for i in range(4)))
    service = EnrichmentService(opensky=OpenSkyClient(session=session))
    for icao in ("aaaaaa", "bbbbbb", "cccccc"):
        await service.enrich(Aircraft(icao=icao))
    assert list(service._cache) == list(service.opensky._cache) == ["bbbbbb", "cccccc"]

    evicted = Aircraft(icao="aaaaaa")
    await service.enrich(evicted)
    assert evicted.registration == "N3"


async def test_faa_concurrent_lookups_share_one_load_that_survives_cancellation(
    tmp_path, monkeypatch
):
    path = tmp_path / "faa.csv"
    path.write_text(
        "N-Number,Mode S Code (Hex),Name,Type Aircraft\n"
        "123AW,ABC123,Owner One,B407\n"
        "456AW,DEF456,Owner Two,C172,surplus\n"
    )
    started, release = threading.Event(), threading.Event()
    loads, normalized = [], []
    read, normalize = faa_module._read_registry, faa_module._normalize_key

    def blocking_read(csv_path):
        loads.append(threading.current_thread())
        result = read(csv_path)
        started.set()
        assert release.wait(5)
        return result

    monkeypatch.setattr(faa_module, "_read_registry", blocking_read)
    monkeypatch.setattr(
        faa_module, "_normalize_key", lambda key: normalized.append(key) or normalize(key)
    )
    registry = FaaRegistry(path)
    try:
        cancelled = asyncio.create_task(registry.lookup("N123AW"))
        by_registration = asyncio.create_task(registry.lookup("N123AW"))
        by_icao = asyncio.create_task(registry.lookup_icao("def456"))
        assert await asyncio.to_thread(started.wait, 5)
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        assert not by_registration.done() and not by_icao.done()
    finally:
        release.set()

    assert await by_registration == {"registration": "N123AW", "owner": "Owner One", "type": "B407"}
    assert await by_icao == {"registration": "N456AW", "owner": "Owner Two", "type": "C172"}
    assert len(loads) == 1 and loads[0] is not threading.main_thread()
    assert len(normalized) == 4


async def test_faa_load_failure_warns_once(tmp_path, caplog):
    registry = FaaRegistry(tmp_path / "missing.csv")
    with caplog.at_level(logging.WARNING, logger="airwatch.enrichment"):
        assert await registry.lookup("N1") is None
        assert await registry.lookup_icao("abc123") is None
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
