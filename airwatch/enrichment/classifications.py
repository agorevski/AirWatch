"""Static aircraft category classification heuristics.

These rules are intentionally conservative and local-only. They look for common
callsign prefixes, registrations, type codes, and ICAO ranges; unknown aircraft
return no categories rather than guessing.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from airwatch.models import Aircraft

known_categories: set[str] = {
    "helicopter",
    "medevac",
    "news",
    "military",
    "law_enforcement",
    "utility",
    "agricultural",
}

CATEGORY_EMOJI: dict[str, str] = {
    "helicopter": "🚁",
    "medevac": "🚑",
    "news": "📰",
    "military": "🪖",
    "law_enforcement": "🚓",
    "utility": "🛠️",
    "agricultural": "🌾",
}

_HELICOPTER_TYPES = {
    "A109",
    "A119",
    "A139",
    "A169",
    "A189",
    "AS50",
    "AS55",
    "B06",
    "B206",
    "B212",
    "B407",
    "B412",
    "B429",
    "EC20",
    "EC30",
    "EC35",
    "EC45",
    "EC55",
    "H125",
    "H130",
    "H135",
    "H145",
    "H500",
    "MD50",
    "MD52",
    "R22",
    "R44",
    "R66",
    "S76",
    "S92",
    "UH60",
}

_MEDEVAC_PREFIXES = (
    "AEROMED",
    "AIRCARE",
    "AIRLIFE",
    "AIRMED",
    "ARCH",
    "LIFEFLIGHT",
    "LIFEGUARD",
    "MEDEVAC",
    "MEDFLIGHT",
    "REACH",
    "STATMEDEVAC",
)
_NEWS_PREFIXES = ("NEWS", "SKYNEWS", "SKYFOX", "SKYKING", "SKYNET", "TV")
_MILITARY_PREFIXES = (
    "AIRFORCE",
    "ARMY",
    "COASTGUARD",
    "CNV",
    "GUARD",
    "JOSA",
    "MARINE",
    "NAVY",
    "RCH",
    "SAM",
    "SPAR",
    "VENUS",
)
_LAW_ENFORCEMENT_PREFIXES = (
    "AIR1",
    "CHP",
    "EAGLE",
    "LAPD",
    "NYPD",
    "POLICE",
    "SHERIFF",
    "TROOPER",
)
_UTILITY_PREFIXES = ("LINEMAN", "PATROL", "PIPELINE", "POWER", "SURVEY", "UTILITY")
_AGRICULTURAL_PREFIXES = ("AG", "CROP", "SPRAY")
_AGRICULTURAL_TYPES = {"AT3P", "AT4T", "AT5T", "AT6T", "AT8T", "C188", "PA25", "P750"}


def classify(aircraft: Aircraft) -> set[str]:
    """Classify an aircraft into known static categories when obvious."""
    categories: set[str] = set()
    callsign = _compact_upper(aircraft.callsign)
    registration = _compact_upper(aircraft.registration)
    aircraft_type = _compact_upper(aircraft.aircraft_type)
    icao = (aircraft.icao or "").strip().lower()

    if _type_in(aircraft_type, _HELICOPTER_TYPES):
        categories.add("helicopter")

    if _starts_with(callsign, _MEDEVAC_PREFIXES) or _matches(registration, (r"^N911", r"^N\d{1,4}(LF|AM)$")):
        categories.add("medevac")

    if _starts_with(callsign, _NEWS_PREFIXES) or _matches(registration, (r"^N\d{1,4}(TV|HD)$",)):
        categories.add("news")

    # US military ADS-B/Mode-S aircraft commonly occupy the AE0000-AEFFFF range.
    if icao.startswith("ae") or _starts_with(callsign, _MILITARY_PREFIXES):
        categories.add("military")

    if _starts_with(callsign, _LAW_ENFORCEMENT_PREFIXES) or _matches(registration, (r"^N\d{1,4}(PD|SD|LE)$",)):
        categories.add("law_enforcement")

    if _starts_with(callsign, _UTILITY_PREFIXES) or _matches(registration, (r"^N\d{1,4}(PL|PX)$",)):
        categories.add("utility")

    if (
        _starts_with(callsign, _AGRICULTURAL_PREFIXES)
        or _type_in(aircraft_type, _AGRICULTURAL_TYPES)
        or _matches(registration, (r"^N\d{1,4}AG$",))
    ):
        categories.add("agricultural")

    return categories


def _compact_upper(value: str | None) -> str:
    return re.sub(r"[\s-]+", "", value or "").upper()


def _starts_with(value: str, prefixes: Iterable[str]) -> bool:
    return bool(value) and any(value.startswith(prefix) for prefix in prefixes)


def _type_in(value: str, type_codes: set[str]) -> bool:
    return bool(value) and any(value == code or value.startswith(code) for code in type_codes)


def _matches(value: str, patterns: Iterable[str]) -> bool:
    return bool(value) and any(re.match(pattern, value) for pattern in patterns)
