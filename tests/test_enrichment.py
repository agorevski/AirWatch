from __future__ import annotations

import asyncio

import pytest

from airwatch.config import config_from_dict
from airwatch.enrichment import EnrichmentService, Whitelist, classify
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
