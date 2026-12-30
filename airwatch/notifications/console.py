"""Console notification sink for local CLI use."""

from __future__ import annotations

import logging
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import TextIO

from ..models import Detection, utcnow
from .base import Notifier
from .suppression import AlertSuppressor

logger = logging.getLogger("airwatch.notifications")


class ConsoleNotifier(Notifier):
    """Prints human-readable alerts to stdout and logs."""

    def __init__(
        self,
        suppressor: AlertSuppressor | None = None,
        *,
        snapshot_dir: str | os.PathLike[str] = "snapshots",
        stream: TextIO | None = None,
        use_color: bool | None = None,
    ) -> None:
        self.suppressor = suppressor
        self.snapshot_dir = Path(snapshot_dir)
        self.stream = stream or sys.stdout
        self.use_color = (
            bool(getattr(self.stream, "isatty", lambda: False)())
            if use_color is None
            else use_color
        ) and "NO_COLOR" not in os.environ

    def wants(self, detection: Detection) -> bool:
        return self.suppressor is None or not self.suppressor.is_suppressed(detection)

    async def send_detection(self, detection: Detection, image_png: bytes | None = None) -> bool:
        if self.suppressor and not self.suppressor.should_send(detection):
            logger.info("Suppressed alert %s", detection.suppression_key())
            return False

        snapshot_path = self._save_snapshot(detection, image_png) if image_png else None
        block = self._format_detection(detection, snapshot_path)
        print(block, file=self.stream, flush=True)
        logger.info("Sent console alert %s", detection.suppression_key())

        if self.suppressor:
            self.suppressor.record(detection)
        return True

    async def send_digest(self, text: str, image_png: bytes | None = None) -> bool:
        snapshot_path = None
        if image_png:
            snapshot_path = self._save_bytes("digest", image_png)
        body = text if snapshot_path is None else f"{text}\n\nSnapshot: {snapshot_path}"
        print(body, file=self.stream, flush=True)
        logger.info("Sent console digest")
        return True

    def _format_detection(self, detection: Detection, snapshot_path: Path | None) -> str:
        emoji = str(detection.metadata.get("emoji") or _emoji_for(detection.detection_type))
        title = detection.title or _humanize(detection.detection_type)
        header = self._color(f"{emoji} {title}", "bold_red")
        lines = [
            "╭─ AirWatch Alert ─────────────────────────",
            f"│ {header}",
            f"│ Aircraft: {_aircraft_label(detection)}",
            f"│ Type: {_humanize(detection.detection_type)}",
            f"│ Location: {_location(detection)}",
            f"│ Altitude: {_altitude(detection)}",
            f"│ Duration: {detection.duration_minutes:.1f} min",
            f"│ Confidence: {detection.confidence}%",
            f"│ Geofence: {detection.geofence_name or 'n/a'}",
        ]
        if detection.summary:
            lines.append(f"│ Summary: {detection.summary}")
        for key, value in _metadata_lines(detection):
            lines.append(f"│ {key}: {value}")
        if snapshot_path:
            lines.append(f"│ Snapshot: {snapshot_path}")
        lines.append("╰──────────────────────────────────────────")
        return "\n".join(lines)

    def _save_snapshot(self, detection: Detection, image_png: bytes) -> Path:
        stem = _safe_filename(
            f"{utcnow().strftime('%Y%m%dT%H%M%SZ')}_{detection.suppression_key()}"
        )
        return self._save_bytes(stem, image_png)

    def _save_bytes(self, stem: str, payload: bytes) -> Path:
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.snapshot_dir / f"{stem}.png"
        path.write_bytes(payload)
        return path

    def _color(self, text: str, color: str) -> str:
        if not self.use_color:
            return text
        codes = {
            "bold_red": "\033[1;31m",
            "bold": "\033[1m",
        }
        return f"{codes.get(color, '')}{text}\033[0m"


def _emoji_for(detection_type: str) -> str:
    mapping = {
        "long_dwell": "🛰️",
        "hover": "🛑",
        "night_activity": "🌙",
        "repeated_passes": "🔁",
        "watchlist": "👀",
    }
    return mapping.get(detection_type, "✈️")


def _humanize(value: str) -> str:
    return value.replace("_", " ").replace("-", " ").title() if value else "Detection"


def _aircraft_label(detection: Detection) -> str:
    parts = [detection.icao.upper()]
    if detection.callsign:
        parts.append(f"callsign {detection.callsign}")
    if detection.registration:
        parts.append(f"reg {detection.registration}")
    return " / ".join(parts)


def _location(detection: Detection) -> str:
    if detection.latitude is None or detection.longitude is None:
        return "n/a"
    return f"{detection.latitude:.5f}, {detection.longitude:.5f}"


def _altitude(detection: Detection) -> str:
    return "n/a" if detection.altitude_ft is None else f"{detection.altitude_ft:,} ft"


def _metadata_lines(detection: Detection) -> list[tuple[str, str]]:
    skipped = {"emoji"}
    lines: list[tuple[str, str]] = []
    for key in sorted(detection.metadata):
        if key in skipped:
            continue
        value = detection.metadata[key]
        if isinstance(value, datetime):
            rendered = value.isoformat()
        else:
            rendered = str(value)
        if len(rendered) > 120:
            rendered = f"{rendered[:117]}..."
        lines.append((_humanize(key), rendered))
    return lines


def _safe_filename(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_") or "airwatch"
