from __future__ import annotations

import logging
import sys
from types import SimpleNamespace
from unittest.mock import Mock

from airwatch.maps import snapshot
from airwatch.models import Track


def test_basemap_failures_warn_once_per_interval_and_still_render(monkeypatch, caplog):
    clock = [10.0]
    contextily = SimpleNamespace(
        add_basemap=Mock(side_effect=OSError("tile server unreachable")),
        providers=SimpleNamespace(OpenStreetMap=SimpleNamespace(Mapnik="osm")),
    )
    monkeypatch.setitem(sys.modules, "contextily", contextily)
    monkeypatch.setattr(snapshot, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(snapshot, "_last_basemap_warning", None)

    def warnings():
        return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]

    with caplog.at_level(logging.WARNING, logger=snapshot.__name__):
        for _ in range(2):
            assert snapshot.render_track_snapshot(Track("abc123")).startswith(b"\x89PNG")
        assert len(warnings()) == 1
        assert "tile error" in warnings()[0]
        assert "tile server unreachable" in warnings()[0]

        clock[0] += snapshot._BASEMAP_WARNING_INTERVAL_SECONDS
        snapshot.render_track_snapshot(Track("abc123"))
        assert len(warnings()) == 2
