"""Build and smoke-test an installed AirWatch wheel outside the source checkout."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path
from zipfile import ZipFile

REQUIRED_MEMBERS = {
    "airwatch/db/schema.sql",
    "airwatch/web/index.html",
    "airwatch/web/manifest.webmanifest",
    "airwatch/web/sw.js",
    "airwatch/web/trajectory.js",
    "airwatch/web/icon-192.png",
    "airwatch/web/icon-512.png",
    "airwatch/web/icon.svg",
    *(f"airwatch/web/{script}.js" for script in (
        "dashboard", "feed", "mobile", "radar", "sky", "insights", "weather", "replay"
    )),
    *(f"airwatch/web/{style}.css" for style in (
        "dashboard", "radar", "sky", "insights", "weather", "replay"
    )),
}


def _run(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    capture_output: bool = False,
) -> subprocess.CompletedProcess[str]:
    print("+", subprocess.list2cmdline(command))
    return subprocess.run(
        command,
        cwd=cwd,
        env=env,
        check=True,
        text=True,
        capture_output=capture_output,
    )


def _venv_python(environment: Path) -> Path:
    if os.name == "nt":
        return environment / "Scripts" / "python.exe"
    return environment / "bin" / "python"


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    work = Path(tempfile.mkdtemp(prefix=".artifact-smoke-", dir=root))
    wheel_dir = work / "wheel"
    environment = work / "venv"
    run_dir = work / "outside-checkout"
    temp_dir = work / "tmp"
    for directory in (wheel_dir, run_dir, temp_dir):
        directory.mkdir()

    clean_env = os.environ.copy()
    clean_env.pop("PYTHONHOME", None)
    clean_env.pop("PYTHONPATH", None)
    clean_env["TEMP"] = str(temp_dir)
    clean_env["TMP"] = str(temp_dir)

    try:
        _run(
            [
                sys.executable,
                "-m",
                "pip",
                "wheel",
                "--no-deps",
                "--wheel-dir",
                str(wheel_dir),
                str(root),
            ],
            cwd=run_dir,
            env=clean_env,
        )
        wheels = list(wheel_dir.glob("airwatch-*.whl"))
        if len(wheels) != 1:
            raise RuntimeError(f"Expected one AirWatch wheel, found: {wheels}")
        wheel = wheels[0]

        with ZipFile(wheel) as archive:
            members = set(archive.namelist())
        missing = REQUIRED_MEMBERS - members
        if missing:
            raise RuntimeError(f"Wheel is missing runtime resources: {sorted(missing)}")

        venv.EnvBuilder(with_pip=True, clear=True).create(environment)
        python = _venv_python(environment)
        try:
            _run(
                [str(python), "-m", "pip", "install", str(wheel)],
                cwd=run_dir,
                env=clean_env,
            )
        except subprocess.CalledProcessError:
            if os.name != "nt" or platform.machine().lower() not in {"arm64", "aarch64"}:
                raise
            print(
                "Full dependency installation is unavailable on Windows ARM; "
                "running the artifact-only smoke with the CLI's pure-Python YAML dependency."
            )
            shutil.rmtree(environment, ignore_errors=True)
            venv.EnvBuilder(with_pip=True, clear=True).create(environment)
            python = _venv_python(environment)
            _run(
                [str(python), "-m", "pip", "install", "PyYAML>=6"],
                cwd=run_dir,
                env=clean_env,
            )
            _run(
                [str(python), "-m", "pip", "install", "--no-deps", str(wheel)],
                cwd=run_dir,
                env=clean_env,
            )

        smoke = _run(
            [
                str(python),
                "-I",
                "-c",
                """
import json
from pathlib import Path
import sys

import airwatch

package_dir = Path(airwatch.__file__).resolve().parent
schema = (package_dir / "db" / "schema.sql").read_text(encoding="utf-8")
index_html = (package_dir / "web" / "index.html").read_text(encoding="utf-8")
assert "CREATE TABLE IF NOT EXISTS aircraft_tracks" in schema
assert "AirWatch Live Map" in index_html
assert Path(sys.prefix).resolve() in package_dir.parents
print(json.dumps({"package_dir": str(package_dir), "resources": ["schema.sql", "index.html"]}))
""",
            ],
            cwd=run_dir,
            env=clean_env,
            capture_output=True,
        )
        details = json.loads(smoke.stdout)
        package_dir = Path(details["package_dir"]).resolve()
        source_package = (root / "airwatch").resolve()
        if package_dir == source_package:
            raise RuntimeError(f"Smoke test imported the source checkout: {package_dir}")

        version = _run(
            [str(python), "-I", "-m", "airwatch", "version"],
            cwd=run_dir,
            env=clean_env,
            capture_output=True,
        )
        if not version.stdout.startswith("airwatch "):
            raise RuntimeError(f"Unexpected CLI output: {version.stdout!r}")

        print(f"Verified {wheel.name}")
        print(f"Installed package: {package_dir}")
        print(version.stdout.strip())
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
