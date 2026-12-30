from __future__ import annotations

import asyncio

import pytest

import airwatch.builder as builder
from airwatch.config import config_from_dict


class CloseSpy:
    def __init__(self, name: str, events: list[str], *, close_error: Exception | None = None):
        self.name = name
        self.events = events
        self.close_error = close_error
        self.close_calls = 0

    async def close(self):
        self.close_calls += 1
        self.events.append(f"close:{self.name}")
        if self.close_error is not None:
            raise self.close_error


def _config(*, database: bool = False):
    return config_from_dict(
        {
            "database": {"enabled": database, "dsn": "postgresql://example/db" if database else ""},
            "redis": {"url": ""},
            "detectors": {},
            "geofences": [],
        }
    )


def _patch_basics(monkeypatch, provider, store, repository=None):
    monkeypatch.setattr(builder, "build_provider", lambda config: provider)
    monkeypatch.setattr(builder, "build_track_store", lambda config, backend: store)
    monkeypatch.setattr(builder, "build_detectors", lambda *args: [])
    monkeypatch.setattr(builder, "_build_enrichment", lambda config: None)

    async def build_repository(config):
        return repository

    monkeypatch.setattr(builder, "_build_repository", build_repository)


async def test_build_engine_provider_factory_failure_acquires_nothing(monkeypatch):
    def fail_provider(config):
        raise RuntimeError("provider failed")

    monkeypatch.setattr(builder, "build_provider", fail_provider)

    with pytest.raises(RuntimeError, match="provider failed"):
        await builder.build_engine(_config(), use_maps=False)


async def test_build_engine_store_failure_closes_provider_only(monkeypatch):
    events: list[str] = []
    provider = CloseSpy("provider", events)
    monkeypatch.setattr(builder, "build_provider", lambda config: provider)

    def fail_store(config, backend):
        raise RuntimeError("store failed")

    monkeypatch.setattr(builder, "build_track_store", fail_store)

    with pytest.raises(RuntimeError, match="store failed"):
        await builder.build_engine(_config(), use_maps=False)

    assert events == ["close:provider"]


async def test_build_engine_notifier_failure_closes_resources_in_reverse_order(monkeypatch):
    events: list[str] = []
    provider = CloseSpy("provider", events)
    store = CloseSpy("store", events)
    repository = CloseSpy("repository", events)
    _patch_basics(monkeypatch, provider, store, repository)

    def fail_notifier(*args, **kwargs):
        raise RuntimeError("notifier failed")

    monkeypatch.setattr(builder, "build_notifier", fail_notifier)

    with pytest.raises(RuntimeError, match="notifier failed"):
        await builder.build_engine(_config(), use_maps=False)

    assert events == ["close:repository", "close:store", "close:provider"]
    assert provider.close_calls == store.close_calls == repository.close_calls == 1


async def test_build_engine_cleanup_continues_when_close_raises(monkeypatch):
    events: list[str] = []
    provider = CloseSpy("provider", events)
    store = CloseSpy("store", events)
    repository = CloseSpy("repository", events, close_error=RuntimeError("close failed"))
    _patch_basics(monkeypatch, provider, store, repository)
    monkeypatch.setattr(
        builder,
        "build_notifier",
        lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("notifier failed")),
    )

    with pytest.raises(RuntimeError, match="close failed") as exc_info:
        await builder.build_engine(_config(), use_maps=False)

    assert events == ["close:repository", "close:store", "close:provider"]
    contexts = []
    current = exc_info.value.__context__
    while current is not None:
        contexts.append(current)
        current = current.__context__
    assert any(isinstance(error, ValueError) and str(error) == "notifier failed" for error in contexts)


async def test_build_engine_transfers_resources_until_explicit_close(monkeypatch):
    events: list[str] = []
    provider = CloseSpy("provider", events)
    store = CloseSpy("store", events)
    repository = CloseSpy("repository", events)
    notifier = CloseSpy("notifier", events)
    _patch_basics(monkeypatch, provider, store, repository)
    monkeypatch.setattr(builder, "build_notifier", lambda *args, **kwargs: notifier)

    engine = await builder.build_engine(_config(), use_maps=False)

    assert events == []
    await engine.close()
    assert events == ["close:provider", "close:store", "close:notifier", "close:repository"]


async def test_repository_schema_failure_closes_and_falls_back(monkeypatch, caplog):
    from airwatch.db.repository import Repository
    from airwatch.notifications.base import NullNotifier

    events: list[str] = []

    class FailingRepository(CloseSpy):
        async def init_schema(self):
            raise RuntimeError("schema failed")

    repository = FailingRepository("repository", events)

    async def create(cls, dsn):
        return repository

    monkeypatch.setattr(Repository, "create", classmethod(create))
    monkeypatch.setattr(builder, "build_provider", lambda config: CloseSpy("provider", events))
    monkeypatch.setattr(
        builder, "build_track_store", lambda config, backend: CloseSpy("store", events)
    )
    monkeypatch.setattr(builder, "build_detectors", lambda *args: [])
    monkeypatch.setattr(builder, "_build_enrichment", lambda config: None)
    monkeypatch.setattr(builder, "build_notifier", lambda *args, **kwargs: NullNotifier())
    engine = await builder.build_engine(_config(database=True), use_maps=False)

    assert engine.repository is None
    assert repository.close_calls == 1
    assert "database unavailable; running without persistence" in caplog.text
    await engine.close()


async def test_repository_readiness_failure_closes_and_falls_back(monkeypatch, caplog):
    from airwatch.db.repository import Repository, RepositoryNotReadyError

    events: list[str] = []

    class UnreadyRepository(CloseSpy):
        async def init_schema(self):
            raise RepositoryNotReadyError(["aircraft_tracks", "geofences"])

    repository = UnreadyRepository("repository", events)

    async def create(cls, dsn):
        return repository

    monkeypatch.setattr(Repository, "create", classmethod(create))

    assert await builder._build_repository(_config(database=True)) is None
    assert events == ["close:repository"]
    assert repository.close_calls == 1
    assert "database unavailable; running without persistence" in caplog.text


async def test_repository_disabled_does_not_create_connection(monkeypatch):
    from airwatch.db.repository import Repository

    async def fail_create(cls, dsn):
        raise AssertionError("database connection should not be created")

    monkeypatch.setattr(Repository, "create", classmethod(fail_create))
    assert await builder._build_repository(_config(database=False)) is None


async def test_build_engine_cancellation_unwinds_repository_store_and_provider(monkeypatch):
    from airwatch.db.repository import Repository

    events: list[str] = []
    provider = CloseSpy("provider", events)
    store = CloseSpy("store", events)
    repository = CloseSpy("repository", events)
    started = asyncio.Event()
    release = asyncio.Event()

    async def init_schema():
        started.set()
        await release.wait()

    repository.init_schema = init_schema

    async def create(cls, dsn):
        return repository

    monkeypatch.setattr(Repository, "create", classmethod(create))
    monkeypatch.setattr(builder, "build_provider", lambda config: provider)
    monkeypatch.setattr(builder, "build_track_store", lambda config, backend: store)
    monkeypatch.setattr(builder, "build_detectors", lambda *args: [])
    monkeypatch.setattr(builder, "_build_enrichment", lambda config: None)

    task = asyncio.create_task(builder.build_engine(_config(database=True), use_maps=False))
    await started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert events == ["close:repository", "close:store", "close:provider"]
    assert provider.close_calls == store.close_calls == repository.close_calls == 1


@pytest.mark.parametrize("build_fails", [False, True])
async def test_enrichment_is_closed_exactly_once(monkeypatch, build_fails):
    events: list[str] = []
    enrichment = CloseSpy("enrichment", events)
    _patch_basics(monkeypatch, CloseSpy("provider", events), CloseSpy("store", events))
    monkeypatch.setattr(builder, "_build_enrichment", lambda config: enrichment)

    def build_notifier(*args, **kwargs):
        if build_fails:
            raise RuntimeError("notifier failed")
        return CloseSpy("notifier", events)

    monkeypatch.setattr(builder, "build_notifier", build_notifier)

    if build_fails:
        with pytest.raises(RuntimeError, match="notifier failed"):
            await builder.build_engine(_config(), use_maps=False)
    else:
        engine = await builder.build_engine(_config(), use_maps=False)
        assert enrichment.close_calls == 0
        await engine.close()

    assert enrichment.close_calls == 1


async def test_discord_created_geofence_reaches_running_engine(monkeypatch):
    events: list[str] = []
    captured = {}
    _patch_basics(monkeypatch, CloseSpy("provider", events), CloseSpy("store", events))

    def build_notifier(*args, services, **kwargs):
        captured["services"] = services
        return CloseSpy("notifier", events)

    monkeypatch.setattr(builder, "build_notifier", build_notifier)
    config = _config()
    engine = await builder.build_engine(config, use_maps=False)

    result = await captured["services"].create_geofence("New", 47.6, -122.3, 5.0)

    assert result["name"] == "New"
    assert [f.name for f in engine.geofences] == ["New"]
    assert [f.name for f in config.geofences] == ["New"]
    await engine.close()
