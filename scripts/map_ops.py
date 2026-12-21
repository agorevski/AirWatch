"""Manage private, versioned AirWatch map installations (Linux, Python 3.13+)."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import venv
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

UNIT = "airwatch-map.service"


def private(path: Path, *, directory=False):
    mode = 0o700 if directory else 0o600
    if directory:
        path.mkdir(parents=True, exist_ok=True, mode=mode)
    if (
        path.is_symlink()
        or not (path.is_dir() if directory else path.is_file())
        or path.stat().st_uid != os.getuid()
        or path.stat().st_mode & 0o7777 != mode
    ):
        raise ValueError(f"require owned, non-link {path} with mode {mode:o}")
    return path


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}", value):
        raise ValueError("invalid release or snapshot name")
    return value


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def systemctl(action):
    subprocess.run(["systemctl", "--user", action, UNIT], check=True)


def require_stopped():
    result = subprocess.check_output(
        ["systemctl", "--user", "show", UNIT, "-p", "ActiveState", "--value"], text=True
    )
    if result.strip() != "inactive":
        raise ValueError(f"stop {UNIT} before proceeding")


def snapshot_db(source, target):
    if source.is_symlink() or not source.is_file() or source.stat().st_size == 0:
        raise ValueError(f"expected nonempty SQLite file: {source}")
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(target)) as dst,
    ):
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError(f"integrity check failed: {source}")


# Run using the selected release, not a possibly different checkout or CLI environment.
CHECK = """
import sys
from airwatch.config import load_config
from airwatch.providers.factory import build_provider
from airwatch.web import resolve_bind_host
cfg = load_config(sys.argv[1])
if not cfg.map.enabled or cfg.map.host not in ('127.0.0.1', 'tailscale', 'tailnet'):
    raise ValueError('require private map host')
if cfg.provider.poll_interval_seconds <= 0:
    raise ValueError('invalid poll interval')
build_provider(cfg.provider)
if sys.argv[2] == 'health':
    import http.client, json
    conn = http.client.HTTPConnection(
        resolve_bind_host(cfg.map.host, cfg.map.interface), cfg.map.port, timeout=2)
    conn.request('GET', '/healthz')
    response = conn.getresponse()
    if response.status != 200 or json.load(response).get('status') != 'ok':
        sys.exit(1)
"""


class Installation:
    def __init__(self):
        def location(name, default):
            base = Path(os.getenv(f"XDG_{name}_HOME") or Path.home() / default)
            if not base.is_absolute():
                raise ValueError("XDG homes must be absolute")
            return private(base / "airwatch", directory=True)

        self.root = location("DATA", ".local/share")
        self.config = location("CONFIG", ".config") / "config.yaml"
        self.state = location("STATE", ".local/state")
        self.releases = private(self.root / "releases", directory=True)
        self.backups = private(self.root / "backups", directory=True)

    def release(self, version):
        path = self.releases / identifier(version)
        private(path / "wheel.sha256")
        if path.is_symlink():
            raise ValueError("unexpected release symlink")
        return path

    def linked(self, name):
        target = (self.root / name).readlink()
        if target.parent != self.releases:
            raise ValueError("unexpected release path")
        return self.release(target.name)

    def link(self, name, release):
        with TemporaryDirectory(dir=self.root) as work:
            staged = Path(work) / name
            staged.symlink_to(release)
            staged.replace(self.root / name)

    def install(self, version, wheel):
        target = self.releases / identifier(version)
        if not wheel.name.lower().startswith("airwatch-") or wheel.suffix != ".whl":
            raise ValueError("expected an AirWatch wheel")
        checksum = digest(wheel)
        if target.exists():
            if (self.release(version) / "wheel.sha256").read_text() != checksum:
                raise ValueError("release name already used for another wheel")
            return
        # Venv scripts contain absolute paths; create in place and mark complete last.
        target.mkdir()
        try:
            venv.create(target, with_pip=True)
            python = target / "bin/python"
            subprocess.run(
                [
                    python,
                    "-I",
                    "-m",
                    "pip",
                    "--isolated",
                    "install",
                    "--no-index",
                    "--only-binary=:all:",
                    "--find-links",
                    wheel.parent,
                    wheel,
                ],
                check=True,
            )
            subprocess.run(
                [python, "-I", "-m", "airwatch", "--help"], check=True, stdout=subprocess.DEVNULL
            )
            (target / "wheel.sha256").write_text(checksum)
        except BaseException:
            shutil.rmtree(target)
            raise

    def validate(self, release, config, *, health=False):
        private(config)
        result = subprocess.run(
            [release / "bin/python", "-I", "-c", CHECK, config, "health" if health else "check"],
            capture_output=True,
            timeout=15,
        )
        if result.returncode:
            raise ValueError("map health failed" if health else "configuration rejected by release")

    def start(self, release):
        systemctl("restart")
        for attempt in range(10):
            try:
                self.validate(release, self.config, health=True)
                systemctl("is-active")
                return
            except ValueError:
                if attempt == 9:
                    raise
                time.sleep(1)

    def activate(self, release):
        self.validate(release, self.config)
        current = self.root / "current"
        old = self.linked("current") if current.is_symlink() else None
        self.link("current", release)
        try:
            self.start(release)
            if old and old != release:
                self.link("previous", old)
        except BaseException:
            print("Activation failed; reverting release", file=sys.stderr)
            if old and old != release:
                self.link("current", old)
                self.start(old)
            else:
                systemctl("stop")
                if not old:
                    current.unlink()
            raise

    def configure(self, release, source):
        private(source)
        require_stopped()
        with TemporaryDirectory(dir=self.config.parent) as work:
            target = Path(work) / "config.yaml"
            shutil.copyfile(source, target)
            self.validate(release, target)
            target.replace(self.config)

    def backup(self, name):
        destination = self.backups / identifier(name)
        if destination.exists():
            raise ValueError("snapshot already exists")
        with TemporaryDirectory(dir=self.backups) as work:
            stage = Path(work)
            shutil.copyfile(private(self.config), stage / "config.yaml")
            for db in sorted(self.state.glob("*.sqlite3")):
                snapshot_db(db, stage / db.name)
            files = {p.name: digest(p) for p in stage.iterdir()}
            (stage / "manifest.json").write_text(json.dumps(files, sort_keys=True))
            stage.rename(destination)
        print(destination)

    def restore(self, name, release):
        origin = self.backups / identifier(name)
        if origin.is_symlink() or not origin.is_dir():
            raise ValueError("invalid backup directory")
        manifest = json.loads(private(origin / "manifest.json").read_text())
        if not isinstance(manifest, dict) or "config.yaml" not in manifest:
            raise ValueError("invalid backup manifest")
        if set(manifest) | {"manifest.json"} != {p.name for p in origin.iterdir()}:
            raise ValueError("incomplete backup")
        for filename, checksum in manifest.items():
            if filename != "config.yaml" and (
                Path(filename).name != filename or not filename.endswith(".sqlite3")
            ):
                raise ValueError("invalid backup member")
            if digest(private(origin / filename)) != checksum:
                raise ValueError("backup checksum mismatch")
        self.validate(release, origin / "config.yaml")
        require_stopped()
        with TemporaryDirectory(dir=self.state) as work:
            for filename in manifest:
                if filename != "config.yaml":
                    snapshot_db(origin / filename, Path(work) / filename)
            # Quarantine even corrupt databases, keeping their original journals together.
            rescue = self.state / f"pre-restore-{time.time_ns()}"
            rescue.mkdir()
            if self.config.exists() or self.config.is_symlink():
                shutil.copyfile(private(self.config), rescue / "config.yaml")
            print(f"Prior files: {rescue}", flush=True)
            require_stopped()
            moved = []
            installed = []
            try:
                for suffix in ("", "-wal", "-shm", "-journal"):
                    for item in self.state.glob(f"*.sqlite3{suffix}"):
                        if item.is_symlink() or not item.is_file():
                            raise ValueError("unexpected state entry")
                        moved.append(item.rename(rescue / item.name))
                for db in Path(work).glob("*.sqlite3"):
                    installed.append(db.replace(self.state / db.name))
                self.configure(release, origin / "config.yaml")
            except BaseException:
                for item in installed:
                    item.unlink()
                for item in moved:
                    item.rename(self.state / item.name)
                raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    install = commands.add_parser("install")
    install.add_argument("version")
    install.add_argument("wheel", type=Path)
    configure = commands.add_parser("configure")
    configure.add_argument("version")
    configure.add_argument("source", type=Path)
    commands.add_parser("activate").add_argument("version")
    commands.add_parser("rollback")
    commands.add_parser("backup").add_argument("name")
    restore = commands.add_parser("restore")
    restore.add_argument("name")
    restore.add_argument("version", help="release to validate against")
    restore.add_argument("--replace", action="store_true", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    app = Installation()
    with (app.root / ".ops.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        match args.action:
            case "install":
                app.install(args.version, args.wheel.resolve())
            case "configure":
                app.configure(app.release(args.version), args.source)
            case "activate":
                app.activate(app.release(args.version))
            case "rollback":
                app.activate(app.linked("previous"))
            case "backup":
                app.backup(args.name)
            case "restore":
                app.restore(args.name, app.release(args.version))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError, sqlite3.Error) as error:
        sys.exit(str(error))
