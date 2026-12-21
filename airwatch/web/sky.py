"""Local aircraft profiles and a collection built from retained daily summaries.

Optional enrichment.sky_catalog is the path to a JSON object keyed by ICAO:
{"abc123": {"registration": "N123", "model": "Example", "country": "United States",
 "operator": "Example", "photo": "n123.jpg", "credit": "Photographer", "license": "CC BY 4.0"}}
Use only photos licensed for display. Files must sit beside the catalog. Restart to reload.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query
from fastapi import Path as PathParam
from fastapi.responses import FileResponse

from airwatch.enrichment.classifications import classify
from airwatch.models import Aircraft

logger = logging.getLogger(__name__)
Icao = Annotated[str, PathParam(pattern=r"^~?[a-zA-Z0-9_-]{1,16}$")]
_PAGE = 30
_COUNTRIES = {
    "C-": "Canada",
    "G-": "United Kingdom",
    "F-": "France",
    "D-": "Germany",
    "VH-": "Australia",
    "ZK-": "New Zealand",
    "PH-": "Netherlands",
    "EI-": "Ireland",
    "HB-": "Switzerland",
    "EC-": "Spain",
    "I-": "Italy",
    "OE-": "Austria",
}
_OPERATORS = {
    "AAL": "American Airlines",
    "UAL": "United Airlines",
    "DAL": "Delta Air Lines",
    "SWA": "Southwest Airlines",
    "ASA": "Alaska Airlines",
    "ACA": "Air Canada",
    "BAW": "British Airways",
    "DLH": "Lufthansa",
    "AFR": "Air France",
    "FDX": "FedEx Express",
    "UPS": "UPS Airlines",
    "QFA": "Qantas",
}


def _catalog(engine: Any) -> tuple[dict[str, dict[str, str]], dict[str, Path]]:
    entries: dict[str, dict[str, str]] = {}
    photos: dict[str, Path] = {}
    setting = getattr(getattr(engine, "config", None), "enrichment", {}).get("sky_catalog")
    if not isinstance(setting, (str, Path)) or not setting:
        return entries, photos
    path = Path(setting)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("expected an object keyed by ICAO")
    except (ValueError, OSError):
        logger.warning("Cannot load Sky catalog", exc_info=True)
        return entries, photos
    for key, item in data.items():
        if not isinstance(item, dict):
            continue
        icao = key.lower()
        entry = entries[icao] = {
            k: v.strip()
            for k, v in item.items()
            if k in {
                "model", "registration", "country", "operator", "credit", "license",
                "manufacturer", "year",
            }
            and isinstance(v, str)
            and v.strip()
        }
        name = item.get("photo")
        if (
            entry.get("license")
            and entry.get("credit")
            and isinstance(name, str)
            and Path(name).name == name
            and "\x00" not in name
            and Path(name).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
        ):
            photos[icao] = path.parent / name
    return entries, photos


def _identity(row: dict[str, Any], catalog: dict[str, dict[str, str]]) -> dict[str, Any]:
    local = catalog.get(row["icao"], {})
    registration = (row.get("registration") or local.get("registration") or "").upper().strip()
    callsign = (row.get("callsign") or "").upper().strip()
    country = local.get("country")
    if not country:
        if re.fullmatch(r"N[1-9]\d{0,4}[A-Z]{0,2}", registration) and len(registration) <= 6:
            country = "United States"
        else:
            country = (
                _COUNTRIES.get(registration.partition("-")[0] + "-")
                if "-" in registration
                else None
            )
    operator = local.get("operator")
    if not operator and re.match(r"^[A-Z]{3}\d", callsign):
        operator = _OPERATORS.get(callsign[:3])
    return {
        "icao": row["icao"],
        "callsign": callsign or None,
        "registration": registration or None,
        "aircraft_type": row.get("aircraft_type"),
        "model": local.get("model") or row.get("aircraft_type"),
        "manufacturer": local.get("manufacturer"),
        "year": local.get("year"),
        "country": country,
        "operator": operator,
        "inferred": [
            name
            for name, value in (("country", country), ("operator", operator))
            if value and not local.get(name)
        ],
    }


def _collection(db: sqlite3.Connection, catalog: dict, query: str, offset: int) -> dict:
    # Stream one row per address, not individual positions or whole daily histories.
    rows = db.execute("""
        WITH totals AS (
            SELECT icao, max(day) AS day, min(first_seen) AS first_seen,
                   count(*) AS days, sum(samples) AS samples,
                   max(max_altitude_ft) AS altitude, max(max_speed_kt) AS speed
            FROM daily GROUP BY icao
        )
        SELECT t.*, d.callsign, d.registration, d.aircraft_type, d.last_seen
        FROM totals t JOIN daily d USING (icao, day)
        ORDER BY d.last_seen DESC, t.icao
    """)
    stats: dict[str, Counter] = {
        k: Counter() for k in ("model", "registration", "country", "operator")
    }
    records: dict[str, dict] = {}
    aircraft = []
    total = matches = 0
    for row in rows:
        identity = _identity(dict(row), catalog)
        total += 1
        for key, counts in stats.items():
            counts[identity[key]] += 1
        for field in ("altitude", "speed", "days", "samples"):
            value = row[field]
            if value is not None and (field not in records or records[field]["value"] < value):
                records[field] = {"icao": row["icao"], "value": value}
        if not query or any(query in v.casefold() for v in identity.values() if isinstance(v, str)):
            if offset <= matches < offset + _PAGE:
                aircraft.append(
                    dict(
                        identity,
                        days=row["days"],
                        samples=row["samples"],
                        first_seen=row["first_seen"],
                        last_seen=row["last_seen"],
                    )
                )
            matches += 1
    breakdown = {}
    for key, counts in stats.items():
        unknown = counts.pop(None, 0)
        breakdown[key] = {"unique": len(counts), "unknown": unknown, "top": counts.most_common(10)}
    daily = db.execute("""
        SELECT day, count(*) AS aircraft, sum(samples) AS samples,
               max(max_altitude_ft) AS altitude, max(max_speed_kt) AS speed
        FROM daily GROUP BY day ORDER BY day DESC LIMIT 30
    """)
    return {
        "total": total,
        "matches": matches,
        "aircraft": aircraft,
        "stats": breakdown,
        "records": records,
        "daily": [dict(r) for r in daily],
    }


def _profile(history: Any, icao: str) -> dict:
    with history.reader() as db:
        totals = db.execute(
            """
            SELECT min(first_seen) AS first_seen, max(last_seen) AS last_seen,
                   sum(samples) AS samples, count(*) AS days,
                   min(min_altitude_ft) AS low, max(max_altitude_ft) AS high,
                   max(max_speed_kt) AS speed
            FROM daily WHERE icao=?
        """,
            (icao,),
        ).fetchone()
        days = db.execute(
            """
            SELECT day, first_seen, last_seen, samples, registration, callsign, aircraft_type
            FROM daily WHERE icao=? ORDER BY day DESC LIMIT 30
        """,
            (icao,),
        )
        events = db.execute(
            """
            SELECT detection_type, confidence, last_seen FROM detections
            WHERE icao=? ORDER BY last_seen DESC LIMIT 10
        """,
            (icao,),
        )
        return {
            "totals": dict(totals),
            "daily": [dict(r) for r in days],
            "detections": [dict(r) for r in events],
        }


def register_sky(app: FastAPI, engine: Any) -> None:
    catalog, photos = _catalog(engine)

    @app.get("/api/sky")
    def collection(
        q: Annotated[str, Query(max_length=80)] = "", offset: Annotated[int, Query(ge=0)] = 0
    ) -> dict:
        if engine.history is None:
            return {"enabled": False}
        try:
            with engine.history.reader() as db:
                return {"enabled": True, **_collection(db, catalog, q.strip().casefold(), offset)}
        except (sqlite3.Error, OSError) as exc:
            raise HTTPException(503, "Collection unavailable") from exc

    @app.get("/api/sky/{icao}")
    async def profile(icao: Icao) -> dict:
        icao = icao.lower()
        details: dict[str, Any] = {"daily": [], "detections": [], "totals": None}
        if engine.history is not None:
            try:
                details = await asyncio.to_thread(_profile, engine.history, icao)
            except (sqlite3.Error, OSError):
                details["partial"] = True
        row = dict(icao=icao, **(details["daily"][0] if details["daily"] else {}))
        try:
            current = await engine.store.get_latest(icao)
            if current and current.timestamp.timestamp() >= row.get("last_seen", 0):
                row.update({k: v for k, v in current.to_dict().items() if v is not None})
        except Exception:
            logger.warning("Profile cache unavailable", exc_info=True)
            details["partial"] = True
        identity = _identity(row, catalog)
        categories = classify(Aircraft.from_dict(identity))
        if icao in photos:
            details["photo"] = {k: catalog[icao][k] for k in ("credit", "license")}
        return {**identity, **details, "categories": sorted(categories)}

    @app.get("/api/sky/{icao}/photo")
    def photo(icao: Icao) -> FileResponse:
        path = photos.get(icao.lower())
        if not path or path.is_symlink() or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, headers={"X-Content-Type-Options": "nosniff"})
