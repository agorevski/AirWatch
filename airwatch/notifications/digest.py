"""Daily digest formatting and scheduling helpers."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from ..models import Detection, utcnow

#: Discord rejects messages over 2,000 characters.
MAX_DIGEST_CHARS = 1900
_NEW_AIRCRAFT_SAMPLE = 10
_NEW_AIRCRAFT_KEYS = ("new_aircraft", "new_aircraft_observed", "new_icao", "new_icaos")


def build_daily_digest(
    detections: list[Detection],
    tracks_summary: dict[str, Any] | None = None,
) -> str:
    """Build a digest whose repeated-pass counts require valid detector evidence.

    ``tracks_summary["new_aircraft_count"]`` may give the total when
    ``new_aircraft`` lists only some of them. The result never exceeds
    :data:`MAX_DIGEST_CHARS`.
    """
    tracks_summary = tracks_summary or {}
    counts = Counter(d.icao for d in detections)
    total = len(detections)
    unique = len(counts)

    lines = [
        "## AirWatch Daily Digest",
        "",
        f"- Total detections: **{total}**",
        f"- Unique aircraft alerted: **{unique}**",
    ]

    most_active = counts.most_common(1)
    if most_active:
        icao, count = most_active[0]
        lines.append(f"- Most active aircraft: **{icao.upper()}** ({count} detections)")
    else:
        lines.append("- Most active aircraft: none")

    longest = _longest_loiter(detections)
    if longest:
        lines.append(
            "- Longest loiter/hover: "
            f"**{longest.icao.upper()}** {longest.duration_minutes:.1f} min "
            f"({longest.geofence_name or 'no geofence'})"
        )
    else:
        lines.append("- Longest loiter/hover: none")

    repeated = _most_repeated_passes(detections)
    if repeated:
        detection, passes = repeated
        lines.append(
            "- Most repeated passes: "
            f"**{detection.icao.upper()}** ({passes} passes, "
            f"{detection.geofence_name or 'no geofence'})"
        )
    elif any(d.detection_type == "repeated_passes" for d in detections):
        lines.append("- Most repeated passes: count unavailable")
    else:
        lines.append("- Most repeated passes: none")

    new_aircraft = _new_aircraft(detections, tracks_summary)
    new_count = max(len(new_aircraft), tracks_summary.get("new_aircraft_count", 0))
    if new_count:
        sample = [icao.upper() for icao in sorted(new_aircraft)[:_NEW_AIRCRAFT_SAMPLE]]
        if sample and new_count > len(sample):
            sample.append(f"+{new_count - len(sample)} more")
        suffix = f" ({', '.join(sample)})" if sample else ""
        lines.append(f"- New aircraft observed: **{new_count}**{suffix}")
    else:
        lines.append("- New aircraft observed: none")

    if tracks_summary:
        lines.extend(_tracks_summary_lines(tracks_summary))

    text = "\n".join(lines)
    return text if len(text) <= MAX_DIGEST_CHARS else f"{text[: MAX_DIGEST_CHARS - 1]}…"


@dataclass(slots=True)
class DigestScheduler:
    """Decides when a daily digest should be emitted."""

    digest_hour_utc: int = 13
    clock: Callable[[], datetime] = utcnow

    def __post_init__(self) -> None:
        if not 0 <= self.digest_hour_utc <= 23:
            raise ValueError("digest_hour_utc must be in 0..23")

    def due(self, now: datetime | None = None, last_run: datetime | None = None) -> bool:
        """Return True once per UTC day at or after digest_hour_utc."""
        now = _as_utc(now or self.clock())
        scheduled = now.replace(
            hour=self.digest_hour_utc,
            minute=0,
            second=0,
            microsecond=0,
        )
        if now < scheduled:
            return False
        if last_run is None:
            return True
        return _as_utc(last_run) < scheduled


def _longest_loiter(detections: list[Detection]) -> Detection | None:
    loiters = [
        d
        for d in detections
        if d.detection_type in {"long_dwell", "hover"} or d.detection_type.endswith("_hover")
    ]
    return max(loiters, key=lambda d: d.duration_minutes, default=None)


def _most_repeated_passes(detections: list[Detection]) -> tuple[Detection, int] | None:
    best: tuple[Detection, int] | None = None
    for detection in detections:
        if detection.detection_type != "repeated_passes":
            continue
        passes = _passes_count(detection.metadata)
        if passes is None:
            continue
        if best is None or passes > best[1]:
            best = (detection, passes)
    return best


def _passes_count(metadata: dict[str, Any]) -> int | None:
    for key in ("passes", "pass_count", "passes_count", "count"):
        value = metadata.get(key)
        if value is None:
            continue
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            if value > 0:
                return value
            continue
        if isinstance(value, str):
            stripped = value.strip()
            if stripped and stripped.isascii() and stripped.isdecimal():
                parsed = int(stripped)
                if parsed > 0:
                    return parsed
    return None


def _new_aircraft(
    detections: list[Detection],
    tracks_summary: dict[str, Any],
) -> set[str]:
    for key in _NEW_AIRCRAFT_KEYS:
        value = tracks_summary.get(key)
        if value:
            return {str(item).lower() for item in _as_iterable(value)}

    return {
        d.icao
        for d in detections
        if d.metadata.get("new_aircraft") or d.metadata.get("is_new_aircraft") or d.metadata.get("first_seen")
    }


def _tracks_summary_lines(summary: dict[str, Any]) -> list[str]:
    lines = ["", "### Track Summary"]
    for key in sorted(summary):
        if key in {*_NEW_AIRCRAFT_KEYS, "new_aircraft_count"}:
            continue
        lines.append(f"- {key.replace('_', ' ').title()}: {summary[key]}")
    return lines if len(lines) > 2 else []


def _as_iterable(value: Any) -> list[Any]:
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    try:
        return list(value)
    except TypeError:
        return [value]


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
