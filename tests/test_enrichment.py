from __future__ import annotations

from airwatch.config import config_from_dict
from airwatch.enrichment import EnrichmentService, Whitelist, classify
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
