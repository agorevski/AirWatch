from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
import yaml

import airwatch.main as cli
from airwatch.config import ConfigError
from airwatch.main import _build_parser, main


def test_cli_geofences_lists_example_config(capsys):
    assert main(["geofences", "-c", "config.example.yaml"]) == 0
    output = capsys.readouterr().out
    assert "Home" in output
    assert "OysterProperty" in output


def test_cli_version_outputs_version(capsys):
    assert main(["version"]) == 0
    assert "airwatch" in capsys.readouterr().out


def test_cli_simulate_small_synthetic_no_maps(capsys):
    assert main(["simulate", "--cycles", "5", "--no-maps", "--synthetic"]) == 0
    output = capsys.readouterr().out
    assert "simulate complete" in output


@pytest.mark.parametrize(
    "argv",
    [
        ["simulate", "--cycles", "0"],
        ["simulate", "--cycles", "-1"],
        ["simulate", "--delay", "-0.1"],
        ["simulate", "--delay", "nan"],
        ["simulate", "--delay", "inf"],
        ["detections", "--limit", "0"],
        ["detections", "--limit", "1001"],
    ],
)
def test_cli_rejects_bounded_arguments_before_dispatch(argv, capsys):
    with pytest.raises(SystemExit) as caught:
        main(argv)
    assert caught.value.code == 2
    assert argv[1] in capsys.readouterr().err


@pytest.mark.parametrize(
    ("argv", "attribute", "expected"),
    [
        (["simulate", "--cycles", "1"], "cycles", 1),
        (["simulate", "--delay", "0"], "delay", 0.0),
        (["simulate", "--delay", "0.25"], "delay", 0.25),
        (["detections", "--limit", "1"], "limit", 1),
        (["detections", "--limit", "1000"], "limit", 1000),
    ],
)
def test_cli_accepts_bounded_argument_boundaries(argv, attribute, expected):
    assert getattr(_build_parser().parse_args(argv), attribute) == expected


@pytest.mark.parametrize(
    "argv",
    [
        ["-vv", "-c", "custom.yaml", "run", "--notifier", "discord"],
        ["run", "-vv", "-c", "custom.yaml", "--notifier", "discord"],
    ],
)
def test_shared_options_work_before_and_after_subcommand(argv):
    args = _build_parser().parse_args(argv)
    assert (args.command, args.config, args.verbose, args.notifier) == (
        "run",
        "custom.yaml",
        2,
        "discord",
    )


def test_simulation_retains_shared_and_subcommand_options():
    args = _build_parser().parse_args(
        ["-v", "simulate", "-c", "custom.yaml", "--cycles", "3", "--no-maps"]
    )
    assert (args.command, args.config, args.verbose, args.cycles, args.no_maps) == (
        "simulate",
        "custom.yaml",
        1,
        3,
        True,
    )


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (FileNotFoundError(), "file not found"),
        (PermissionError(), "permission denied"),
        (ConfigError("map.port must be between 1 and 65535"), "map.port"),
    ],
)
def test_cli_reports_expected_config_load_errors(monkeypatch, capsys, error, expected):
    def fail(_path):
        raise error

    monkeypatch.setattr(cli, "load_config", fail)
    assert main(["geofences", "-c", "private.yaml"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "airwatch: cannot load config 'private.yaml'" in captured.err
    assert expected in captured.err
    assert "Traceback" not in captured.err


def test_cli_yaml_error_reports_location_without_source_text(monkeypatch, capsys):
    source_marker = "SECRET-LIKE-SOURCE"

    def fail(_path):
        raise yaml.scanner.ScannerError(
            "while scanning", None, source_marker, yaml.error.Mark("config", 0, 2, 4, "", 0)
        )

    monkeypatch.setattr(cli, "load_config", fail)
    assert main(["geofences", "-c", "broken.yaml"]) == 2
    error = capsys.readouterr().err
    assert "line 3, column 5" in error
    assert source_marker not in error


def test_broken_first_default_candidate_does_not_fall_through(monkeypatch):
    calls = []

    monkeypatch.setattr(cli.os.path, "exists", lambda path: True)

    def fail(path):
        calls.append(path)
        raise ConfigError("root must be a mapping")

    monkeypatch.setattr(cli, "load_config", fail)
    with pytest.raises(cli._ConfigLoadError):
        cli._load(None)
    assert calls == ["config.yaml"]


def test_no_default_candidate_uses_local_mock_config(monkeypatch):
    monkeypatch.setattr(cli.os.path, "exists", lambda path: False)
    config = cli._load(None)
    assert config.provider.type == "mock"
    assert config.notifier == "console"


def test_cli_preserves_keyboard_interrupt_exit_code(monkeypatch, capsys):
    async def interrupt(_args):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_cmd_geofences", interrupt)
    assert main(["geofences"]) == 130
    assert "interrupted" in capsys.readouterr().err


def _application_args(command: list[str]) -> list[str]:
    assert command[:3] == ["python", "-m", "airwatch"]
    return command[3:]


def test_shipped_docker_and_compose_commands_match_cli_contract():
    dockerfile = Path("Dockerfile").read_text(encoding="utf-8")
    match = re.search(r"^CMD\s+(\[.*\])$", dockerfile, re.MULTILINE)
    assert match is not None
    commands = [json.loads(match.group(1))]

    compose = yaml.safe_load(Path("docker-compose.yml").read_text(encoding="utf-8"))
    commands.extend(
        shlex.split(compose["services"][service]["command"])
        for service in ("backend", "discord-bot")
    )

    parsed = [_build_parser().parse_args(_application_args(command)) for command in commands]
    assert [(args.command, args.config, args.notifier) for args in parsed] == [
        ("run", "/app/config.yaml", None),
        ("run", "/app/config.yaml", None),
        ("run", "/app/config.yaml", "discord"),
    ]


def test_makefile_quotes_overridden_config_path():
    makefile = Path("Makefile").read_text(encoding="utf-8")
    assert 'simulate --config "$(CONFIG)"' in makefile


def test_simulate_keeps_live_services_offline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused/airwatch")
    config = tmp_path / "live.yaml"
    config.write_text(
        "provider: {type: dump1090}\n"
        "database: {enabled: true, dsn: ENV}\n"
        "enrichment: {opensky: {enabled: true}}\n"
        "geofences: [{name: Test, lat: 47.61, lon: -122.33, radius_miles: 10}]\n"
        "detectors: {unknown_aircraft: true}\n"
    )
    connect, fetch, basemap = AsyncMock(), AsyncMock(return_value=None), Mock()
    monkeypatch.setattr("airwatch.db.repository.Repository.create", connect)
    monkeypatch.setattr("airwatch.enrichment.opensky.OpenSkyClient._fetch", fetch)
    monkeypatch.setattr("airwatch.maps.snapshot._maybe_add_basemap", basemap)

    assert main(["simulate", "-c", str(config), "--cycles", "1"]) == 0
    connect.assert_not_awaited()
    fetch.assert_not_awaited()
    basemap.assert_not_called()
    assert list((tmp_path / "snapshots").glob("*.png"))


@pytest.mark.parametrize(("flags", "expected"), [([], 0), (["--synthetic"], 1)])
def test_simulate_replay_unless_synthetic_requested(tmp_path, capsys, flags, expected):
    scenario = tmp_path / "empty.jsonl"
    scenario.write_text('{"aircraft": []}\n')
    config = tmp_path / "replay.yaml"
    config.write_text(
        f"provider: {{type: mock, scenario: '{scenario}'}}\n"
        "database: {enabled: false}\n"
        "geofences: [{name: Test, lat: 47.61, lon: -122.33, radius_miles: 10}]\n"
        "detectors: {unknown_aircraft: true}\n"
    )
    assert main(["simulate", "-c", str(config), "--cycles", "1", "--no-maps", *flags]) == 0
    assert f"simulate complete: {expected} detection(s)" in capsys.readouterr().out


def test_detections_prints_aircraft_from_repository_rows(tmp_path, monkeypatch, capsys):
    from airwatch.db.repository import _detection_row_to_dict

    columns = (
        "id aircraft_icao detection_type confidence first_seen last_seen geofence_name callsign "
        "registration lat lon altitude_ft title summary metadata_json created_at"
    ).split()
    row = dict.fromkeys(columns) | {"aircraft_icao": "abc123", "detection_type": "hover"}
    repository = AsyncMock()
    repository.get_detections.return_value = [_detection_row_to_dict(row)]
    monkeypatch.setattr(
        "airwatch.db.repository.Repository.create", AsyncMock(return_value=repository)
    )
    config = tmp_path / "db.yaml"
    config.write_text("database: {enabled: true, dsn: 'postgresql://unused/airwatch'}\n")

    assert main(["detections", "-c", str(config)]) == 0
    assert "abc123 conf=" in capsys.readouterr().out
