from __future__ import annotations

from datetime import UTC, datetime

import pytest

from airwatch.config import ProviderConfig
from airwatch.providers.adsbexchange import AdsbExchangeProvider, parse_adsb_aircraft
from airwatch.providers.base import ProviderPayloadError
from airwatch.providers.dump1090 import Dump1090Provider
from airwatch.providers.factory import build_provider
from airwatch.providers.mock import MockProvider, synthetic_aircraft, write_sample_scenario


async def test_mock_provider_synthetic_returns_aircraft_and_advances():
    provider = MockProvider({"scenario": "synthetic", "poll_interval_seconds": 30})
    first = await provider.get_aircraft()
    second = await provider.get_aircraft()
    assert first
    assert second
    assert first[0].timestamp < second[0].timestamp
    assert first[0].latitude != second[0].latitude or first[0].longitude != second[0].longitude


def test_synthetic_aircraft_is_deterministic_for_fixed_step_and_timestamp():
    ts = datetime(2026, 1, 1, tzinfo=UTC)
    first = [a.to_dict() for a in synthetic_aircraft(42, timestamp=ts)]
    second = [a.to_dict() for a in synthetic_aircraft(42, timestamp=ts)]
    assert first == second
    assert len(first) >= 5


async def test_write_sample_scenario_replays_through_mock_provider(tmp_path):
    path = write_sample_scenario(tmp_path / "scenario.jsonl", steps=2, interval_seconds=15)
    provider = MockProvider({"scenario": str(path), "poll_interval_seconds": 15})
    first = await provider.get_aircraft()
    second = await provider.get_aircraft()
    assert first and second
    assert [a.icao for a in first] == [a.icao for a in second]
    assert first[0].timestamp < second[0].timestamp


def test_build_provider_factory_mapping_and_unknown_error():
    provider = build_provider(ProviderConfig(type="mock", options={"scenario": "synthetic"}))
    assert isinstance(provider, MockProvider)

    with pytest.raises(ValueError, match="Unknown aircraft provider"):
        build_provider(ProviderConfig(type="nope"))


def test_http_providers_avoid_brotli_and_allow_override():
    # Some public ADS-B hosts return Content-Encoding: br when brotli is offered,
    # which fails on environments with an incompatible brotli binding. The HTTP
    # providers must request only gzip/deflate by default.
    for provider in (AdsbExchangeProvider({}), Dump1090Provider({})):
        encoding = provider.headers.get("Accept-Encoding", "")
        assert "gzip" in encoding and "deflate" in encoding
        assert "br" not in encoding

    # An explicit user-supplied header still wins.
    overridden = AdsbExchangeProvider({"headers": {"Accept-Encoding": "identity"}})
    assert overridden.headers["Accept-Encoding"] == "identity"

    payload = {
        "ac": [
            {
                "hex": "ABC123",
                "flight": " TEST42 ",
                "r": "N42AW",
                "lat": "47.61",
                "lon": "-122.33",
                "alt_baro": "1200",
                "gs": "145.5",
                "track": "89",
                "baro_rate": "512",
                "t": "B407",
            },
            {"hex": "NOPOS"},
        ]
    }
    aircraft = parse_adsb_aircraft(payload, source="adsbexchange", require_position=True)
    assert len(aircraft) == 1
    ac = aircraft[0]
    assert ac.icao == "abc123"
    assert ac.callsign == "TEST42"
    assert ac.registration == "N42AW"
    assert ac.latitude == 47.61
    assert ac.longitude == -122.33
    assert ac.altitude_ft == 1200
    assert ac.ground_speed_kt == 145.5
    assert ac.heading == 89
    assert ac.vertical_rate == 512
    assert ac.aircraft_type == "B407"
    assert ac.source == "adsbexchange"


def test_dump1090_parser_uses_adsb_schema_and_ground_altitude():
    payload = {
        "aircraft": [
            {
                "hex": "DEF456",
                "flight": "DUMP1",
                "lat": 45.5,
                "lon": -122.6,
                "alt_baro": "ground",
                "gs": 0,
                "track": 180,
            }
        ]
    }
    aircraft = parse_adsb_aircraft(payload, source=Dump1090Provider.name, require_position=True)
    assert len(aircraft) == 1
    assert aircraft[0].icao == "def456"
    assert aircraft[0].altitude_ft == 0
    assert aircraft[0].source == "dump1090"


@pytest.mark.parametrize("payload", [[], {"ac": []}, {"aircraft": []}])
def test_adsb_parser_accepts_valid_empty_envelopes(payload):
    assert parse_adsb_aircraft(payload, source="test") == []


@pytest.mark.parametrize(
    "payload",
    [None, "invalid", {}, {"error": "unavailable"}, {"ac": None}, {"aircraft": {}}],
)
def test_adsb_parser_rejects_invalid_envelopes_without_echoing_payload(payload):
    with pytest.raises(ProviderPayloadError) as exc_info:
        parse_adsb_aircraft(payload, source="test")

    assert "unavailable" not in str(exc_info.value)
    assert repr(payload) not in str(exc_info.value)


def test_adsb_parser_preserves_ac_precedence_and_skips_invalid_rows():
    valid = {"hex": "ABC123", "lat": 47.61, "lon": -122.33}
    payload = {"ac": [valid, "invalid", {"hex": "NOPOS"}], "aircraft": []}
    assert [aircraft.icao for aircraft in parse_adsb_aircraft(payload, source="test")] == [
        "abc123"
    ]

    with pytest.raises(ProviderPayloadError, match="'ac'"):
        parse_adsb_aircraft({"ac": None, "aircraft": [valid]}, source="test")


class _FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    def raise_for_status(self):
        return None

    async def json(self, **kwargs):
        return self.payload


class _FakeSession:
    closed = False

    def __init__(self, payload):
        self.payload = payload

    def get(self, *args, **kwargs):
        return _FakeResponse(self.payload)


@pytest.mark.parametrize(
    "provider",
    [AdsbExchangeProvider({}), Dump1090Provider({})],
)
async def test_http_providers_propagate_invalid_envelope(provider):
    provider._session = _FakeSession({"error": "unavailable"})
    with pytest.raises(ProviderPayloadError):
        await provider.get_aircraft()
