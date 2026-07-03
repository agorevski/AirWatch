"""Aircraft enrichment (FAA registry, OpenSky, classifications, whitelist)."""

from __future__ import annotations

from .classifications import classify, known_categories
from .service import EnrichmentService
from .whitelist import Whitelist

__all__ = ["EnrichmentService", "Whitelist", "classify", "known_categories"]
