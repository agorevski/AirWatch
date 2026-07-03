from __future__ import annotations

from airwatch.main import main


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
