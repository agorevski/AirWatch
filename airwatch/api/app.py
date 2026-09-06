"""FastAPI application factory for AirWatch."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Protocol, cast

from fastapi import Depends, FastAPI, HTTPException, Query, Response, status

from airwatch import __version__
from airwatch.config import AirWatchConfig
from airwatch.geo import Geofence

from .schemas import DetectionOut, GeofenceIn, GeofenceOut, HealthResponse


class RepositoryProtocol(Protocol):
    """Repository methods required by the REST API."""

    async def list_geofences(self) -> list[Geofence]:
        """Return all configured geofences."""

    async def add_geofence(self, geofence: Geofence) -> int:
        """Persist a geofence and return its id."""

    async def delete_geofence(self, id: int) -> bool:
        """Delete a geofence by id."""

    async def get_detections(
        self,
        limit: int,
        detection_type: str | None,
        icao: str | None,
        since: datetime | None,
    ) -> list[dict[str, Any]]:
        """Return matching detections."""

    async def get_detection(self, id: int) -> dict[str, Any] | None:
        """Return a detection by id."""


RepositoryProvider = Callable[[], RepositoryProtocol | Awaitable[RepositoryProtocol | None] | None]


def _repository_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Repository is not configured",
    )


async def get_repository() -> RepositoryProtocol:
    """Default repository dependency."""
    raise _repository_unavailable()


_DEFAULT_REPOSITORY_DEPENDENCY = get_repository


def _build_repository_dependency(
    repository: RepositoryProtocol | None,
    provider: RepositoryProvider | None,
) -> Callable[[], Awaitable[RepositoryProtocol]]:
    async def dependency() -> RepositoryProtocol:
        if repository is not None:
            return repository
        if provider is None:
            raise _repository_unavailable()

        resolved = provider()
        if inspect.isawaitable(resolved):
            resolved = await resolved
        if resolved is None:
            raise _repository_unavailable()
        return cast(RepositoryProtocol, resolved)

    return dependency


def create_app(
    repository: RepositoryProtocol | None = None,
    get_repository: RepositoryProvider | None = None,
    config: AirWatchConfig | None = None,
) -> FastAPI:
    """Create the AirWatch FastAPI application."""
    api_config = config or AirWatchConfig()
    repository_dependency: Callable[[], Awaitable[RepositoryProtocol]]
    if repository is None and get_repository is None:
        repository_dependency = _DEFAULT_REPOSITORY_DEPENDENCY
    else:
        repository_dependency = _build_repository_dependency(repository, get_repository)

    app = FastAPI(title="AirWatch API", version=__version__)
    app.state.config = api_config
    app.state.repository_dependency = repository_dependency

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        """Return API health without requiring a repository."""
        return HealthResponse(
            status="ok",
            version=__version__,
            time=datetime.now(UTC),
        )

    @app.get("/geofences", response_model=list[GeofenceOut])
    async def list_geofences(
        repo: RepositoryProtocol = Depends(repository_dependency),  # noqa: B008
    ) -> list[GeofenceOut]:
        """List geofences."""
        geofences = await repo.list_geofences()
        return [GeofenceOut.from_geofence(geofence) for geofence in geofences]

    @app.post(
        "/geofences",
        response_model=GeofenceOut,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_geofence(
        geofence_in: GeofenceIn,
        repo: RepositoryProtocol = Depends(repository_dependency),  # noqa: B008
    ) -> GeofenceOut:
        """Create a geofence."""
        geofence = geofence_in.to_geofence()
        geofence.id = await repo.add_geofence(geofence)
        return GeofenceOut.from_geofence(geofence)

    @app.delete("/geofences/{id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_geofence(
        id: int,
        repo: RepositoryProtocol = Depends(repository_dependency),  # noqa: B008
    ) -> Response:
        """Delete a geofence."""
        deleted = await repo.delete_geofence(id)
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Geofence not found")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get("/detections", response_model=list[DetectionOut])
    async def list_detections(
        repo: RepositoryProtocol = Depends(repository_dependency),  # noqa: B008
        detection_type: str | None = Query(default=None, alias="type"),
        icao: str | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
        since: datetime | None = None,
    ) -> list[DetectionOut]:
        """List detections."""
        detections = await repo.get_detections(limit, detection_type, icao, since)
        return [DetectionOut.model_validate(detection) for detection in detections]

    @app.get("/detections/{id}", response_model=DetectionOut)
    async def get_detection(
        id: int,
        repo: RepositoryProtocol = Depends(repository_dependency),  # noqa: B008
    ) -> DetectionOut:
        """Get one detection."""
        detection = await repo.get_detection(id)
        if detection is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Detection not found")
        return DetectionOut.model_validate(detection)

    return app


app = create_app()
