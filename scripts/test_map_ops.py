"""Offline drill: isolated XDG homes, synthetic data and no user-manager access."""

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import map_ops
import pytest

map_ops_original_stop = map_ops.require_stopped


@pytest.fixture
def app(monkeypatch):
    old = os.umask(0o077)
    try:
        with TemporaryDirectory(dir=Path.cwd()) as directory:
            home = Path(directory)
            monkeypatch.chdir(home)
            monkeypatch.setenv("HOME", directory)
            monkeypatch.setenv("TMPDIR", directory)
            for kind in ("STATE", "CONFIG", "DATA"):
                monkeypatch.setenv(f"XDG_{kind}_HOME", str(home / kind))
            monkeypatch.setattr(map_ops, "systemctl", lambda action: pytest.fail(action))
            monkeypatch.setattr(map_ops, "require_stopped", lambda: None)
            app = map_ops.Installation()
            run = subprocess.run

            def validate_in_test_venv(command, **kwargs):
                if map_ops.CHECK in command:
                    command = [sys.executable, *command[1:]]
                return run(command, **kwargs)

            monkeypatch.setattr(subprocess, "run", validate_in_test_venv)
            for version in ("v1", "v2"):
                release = app.releases / version
                release.mkdir()
                (release / "wheel.sha256").write_text("fixture")
            app.config.write_text("provider: {type: mock}\nmap: {host: 127.0.0.1}\n")
            yield app
    finally:
        os.umask(old)


def test_install_offline(app):
    wheel = Path.cwd() / "airwatch-1-py3-none-any.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr("airwatch/__init__.py", "")
        archive.writestr("airwatch/__main__.py", "")
        archive.writestr(
            "airwatch-1.dist-info/METADATA", "Metadata-Version: 2.1\nName: airwatch\nVersion: 1\n"
        )
        archive.writestr(
            "airwatch-1.dist-info/WHEEL",
            "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        archive.writestr("airwatch-1.dist-info/RECORD", "")
    app.install("v3", wheel)
    app.install("v3", wheel)
    wheel.write_bytes(b"changed")
    with pytest.raises(ValueError, match="already used"):
        app.install("v3", wheel)


def test_activation_failure_and_rollback(app, monkeypatch):
    first, second = app.release("v1"), app.release("v2")
    starts = []

    def start(release):
        starts.append(release)
        if release == second:
            raise subprocess.CalledProcessError(1, "fake")

    monkeypatch.setattr(app, "start", start)
    app.activate(first)
    with pytest.raises(subprocess.CalledProcessError):
        app.activate(second)
    assert app.linked("current") == first
    assert starts == [first, second, first]
    monkeypatch.setattr(app, "start", starts.append)
    app.activate(second)
    app.activate(app.linked("previous"))
    assert app.linked("current") == first
    assert app.linked("previous") == second


def test_settings_permissions_validation_and_replace(app):
    original = app.config.read_bytes()
    candidate = Path("candidate")
    candidate.write_text("map: {host: 0.0.0.0}")
    candidate.chmod(0o644)
    release = app.release("v1")
    with pytest.raises(ValueError, match="600"):
        app.configure(release, candidate)
    candidate.chmod(0o600)
    with pytest.raises(ValueError, match="rejected"):
        app.configure(release, candidate)
    assert app.config.read_bytes() == original
    candidate.write_text("map: {host: 127.0.0.1, port: 7777}")
    app.configure(release, candidate)
    assert app.config.read_bytes() == candidate.read_bytes()
    assert app.config.stat().st_mode & 0o777 == 0o600


def test_restore_wal_and_bad_snapshot(app, monkeypatch):
    db = app.state / "history.sqlite3"
    with closing(sqlite3.connect(db, isolation_level=None)) as conn:
        conn.execute("pragma journal_mode=wal")
        conn.execute("create table points as select 42 as n")
        app.backup("first")
        conn.execute("delete from points")
        app.backup("bad")
    (app.backups / "bad/history.sqlite3").write_bytes(b"truncated")
    release = app.release("v1")
    with pytest.raises(ValueError, match="checksum"):
        app.restore("bad", release)
    with closing(sqlite3.connect(db)) as conn:
        assert not conn.execute("select * from points").fetchall()
    with monkeypatch.context() as mock:
        mock.setattr(map_ops, "require_stopped", map_ops_original_stop)
        mock.setattr(subprocess, "check_output", lambda *args, **kwargs: "active")
        with pytest.raises(ValueError, match="stop"):
            app.restore("first", release)
    app.restore("first", release)
    assert len(list(app.state.glob("pre-restore-*/history.sqlite3"))) == 1
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("select * from points").fetchall() == [(42,)]
