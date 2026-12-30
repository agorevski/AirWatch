"""Static PNG map snapshots for aircraft tracks."""

from __future__ import annotations

import logging
import math
import time
from io import BytesIO

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt

from airwatch.geo import Geofence, destination_point
from airwatch.models import Detection, Track

logger = logging.getLogger(__name__)

_BASEMAP_WARNING_INTERVAL_SECONDS = 3600.0
_last_basemap_warning: float | None = None


def render_track_snapshot(
    track: Track,
    geofence: Geofence | None = None,
    detection: Detection | None = None,
    title: str | None = None,
    *,
    use_basemap: bool = True,
) -> bytes:
    """Render a track and optional geofence to PNG bytes."""
    fig, ax = plt.subplots(figsize=(8, 6))

    try:
        bounds = _plot_geofence(ax, geofence)
        track_bounds = _plot_track(ax, track)
        bounds.extend(track_bounds)

        if detection and detection.latitude is not None and detection.longitude is not None:
            bounds.append(
                (detection.latitude, detection.longitude, detection.latitude, detection.longitude)
            )

        _set_axis_limits(ax, bounds)
        _set_aspect(ax, bounds)
        if use_basemap:
            _maybe_add_basemap(ax)

        snapshot_title = title if title is not None else (detection.title if detection else "")
        ax.set_title(snapshot_title or "Track snapshot")
        ax.set_xlabel("Longitude")
        ax.set_ylabel("Latitude")
        ax.grid(True, alpha=0.25)

        if detection:
            ax.text(
                0.01,
                0.01,
                (
                    f"Confidence: {detection.confidence}% · "
                    f"Duration: {detection.duration_minutes:.1f} min"
                ),
                transform=ax.transAxes,
                fontsize=8,
                va="bottom",
                bbox={"facecolor": "white", "alpha": 0.75, "edgecolor": "none"},
            )

        handles, labels = ax.get_legend_handles_labels()
        if handles and labels:
            ax.legend(loc="best", fontsize=8)

        fig.tight_layout()
        buf = BytesIO()
        fig.savefig(buf, format="png", dpi=140)
        return buf.getvalue()
    finally:
        plt.close(fig)


def _plot_track(ax: plt.Axes, track: Track) -> list[tuple[float, float, float, float]]:
    points = track.points
    if not points:
        ax.text(
            0.5,
            0.5,
            "No track points available",
            transform=ax.transAxes,
            ha="center",
            va="center",
            fontsize=12,
            alpha=0.7,
        )
        return []

    lats = [p.latitude for p in points]
    lons = [p.longitude for p in points]
    label = _track_label(track)

    if len(points) == 1:
        ax.scatter(lons, lats, c="#2ca02c", s=70, label="Start", zorder=4)
        ax.scatter(lons, lats, c="#d62728", s=45, label="Current", zorder=5)
    else:
        ax.plot(
            lons,
            lats,
            "-o",
            color="#1f77b4",
            markersize=4,
            linewidth=1.6,
            label=label or "Track",
            zorder=3,
        )
        ax.scatter(lons[0], lats[0], c="#2ca02c", s=70, label="Start", zorder=5)
        ax.scatter(lons[-1], lats[-1], c="#d62728", s=70, label="Current", zorder=5)

    if label:
        ax.annotate(
            label,
            (lons[-1], lats[-1]),
            xytext=(6, 6),
            textcoords="offset points",
            fontsize=8,
            bbox={"facecolor": "white", "alpha": 0.7, "edgecolor": "none"},
        )

    return [(min(lats), min(lons), max(lats), max(lons))]


def _plot_geofence(
    ax: plt.Axes, geofence: Geofence | None
) -> list[tuple[float, float, float, float]]:
    if geofence is None:
        return []

    if geofence.kind == "radius":
        if (
            geofence.center_lat is None
            or geofence.center_lon is None
            or geofence.radius_miles is None
        ):
            return []
        circle = [
            destination_point(
                geofence.center_lat,
                geofence.center_lon,
                bearing,
                geofence.radius_miles,
            )
            for bearing in range(0, 360, 5)
        ]
        circle.append(circle[0])
        lats = [p[0] for p in circle]
        lons = [p[1] for p in circle]
        ax.plot(lons, lats, color="#ff7f0e", linewidth=1.5, label=f"{geofence.name} geofence")
        ax.fill(lons, lats, color="#ff7f0e", alpha=0.12)
        ax.scatter(
            [geofence.center_lon],
            [geofence.center_lat],
            c="#ff7f0e",
            marker="+",
            s=70,
            label="Geofence center",
            zorder=4,
        )
    else:
        if len(geofence.polygon) < 3:
            return []
        polygon = list(geofence.polygon)
        if polygon[0] != polygon[-1]:
            polygon.append(polygon[0])
        lats = [p[0] for p in polygon]
        lons = [p[1] for p in polygon]
        ax.plot(lons, lats, color="#9467bd", linewidth=1.5, label=f"{geofence.name} geofence")
        ax.fill(lons, lats, color="#9467bd", alpha=0.15)

    bbox = geofence.bounding_box()
    return [bbox] if bbox else []


def _set_axis_limits(ax: plt.Axes, bounds: list[tuple[float, float, float, float]]) -> None:
    if not bounds:
        ax.set_xlim(-1.0, 1.0)
        ax.set_ylim(-1.0, 1.0)
        return

    min_lat = min(b[0] for b in bounds)
    min_lon = min(b[1] for b in bounds)
    max_lat = max(b[2] for b in bounds)
    max_lon = max(b[3] for b in bounds)

    lat_span = max_lat - min_lat
    lon_span = max_lon - min_lon
    lat_margin = 0.02 if lat_span == 0 else max(lat_span * 0.08, 0.005)
    lon_margin = 0.02 if lon_span == 0 else max(lon_span * 0.08, 0.005)

    ax.set_ylim(max(-90.0, min_lat - lat_margin), min(90.0, max_lat + lat_margin))
    ax.set_xlim(max(-180.0, min_lon - lon_margin), min(180.0, max_lon + lon_margin))


def _set_aspect(ax: plt.Axes, bounds: list[tuple[float, float, float, float]]) -> None:
    if bounds:
        min_lat = min(b[0] for b in bounds)
        max_lat = max(b[2] for b in bounds)
        mean_lat = (min_lat + max_lat) / 2.0
    else:
        mean_lat = 0.0
    cos_lat = max(abs(math.cos(math.radians(mean_lat))), 1e-6)
    ax.set_aspect(1.0 / cos_lat, adjustable="box")


def _maybe_add_basemap(ax: plt.Axes) -> None:
    try:
        import contextily as cx
    except ImportError:
        return

    try:
        cx.add_basemap(
            ax,
            crs="EPSG:4326",
            source=cx.providers.OpenStreetMap.Mapnik,
            attribution_size=6,
            alpha=0.35,
        )
    except Exception as error:
        _log_basemap_failure(error)


def _log_basemap_failure(error: Exception) -> None:
    """Warn at most once per interval so a tile outage does not flood the logs."""
    global _last_basemap_warning
    now = time.monotonic()
    recently_warned = (
        _last_basemap_warning is not None
        and now - _last_basemap_warning < _BASEMAP_WARNING_INTERVAL_SECONDS
    )
    if not recently_warned:
        _last_basemap_warning = now
    logger.log(
        logging.DEBUG if recently_warned else logging.WARNING,
        "Basemap tile error; rendering snapshot without basemap: %s: %s",
        type(error).__name__,
        error,
    )


def _track_label(track: Track) -> str:
    parts = [track.icao.upper()]
    if track.callsign:
        parts.append(track.callsign)
    return " / ".join(part for part in parts if part)
