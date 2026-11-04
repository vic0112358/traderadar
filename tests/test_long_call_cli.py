"""CLI contract, local storage boundaries and offline operation."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from traderadar.cli import app


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CliRunner:
    monkeypatch.chdir(tmp_path)
    return CliRunner()


def test_scan_help_does_not_write(runner: CliRunner, tmp_path: Path) -> None:
    assert runner.invoke(app, ["scan", "long-call", "--help"]).exit_code == 0
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "args",
    [
        ["--limit", "0"],
        ["--profile", "recovery"],
        ["--setup", "SHOCK_RECOVERY"],
        ["--profile", "core", "--setup", "TACTICAL_EMA200_BOUNCE"],
    ],
)
def test_scan_argument_errors(runner: CliRunner, args: list[str]) -> None:
    result = runner.invoke(app, ["--format", "json", "scan", "long-call", *args])
    assert result.exit_code == 2, result.output


def test_scan_missing_database_does_not_initialize(runner: CliRunner, tmp_path: Path) -> None:
    result = runner.invoke(app, ["--format", "json", "scan", "long-call"])
    assert result.exit_code == 1
    assert "upgrade" in json.loads(result.stdout)["error"]
    assert not list(tmp_path.iterdir())


def test_empty_scan_offline_and_unknown_symbol_failure(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("Scanner invoked provider or feature compute")

    monkeypatch.setattr("traderadar.providers.yahoo.YFinanceProvider.fetch_daily_bars", forbidden)
    monkeypatch.setattr(
        "traderadar.providers.nasdaq.NasdaqTraderProvider.fetch_listings", forbidden
    )
    monkeypatch.setattr("traderadar.features.service.FeatureService.compute", forbidden)
    assert runner.invoke(app, ["init"]).exit_code == 0
    result = runner.invoke(app, ["--format", "json", "scan", "long-call", "--weekly-context"])
    assert result.exit_code == 0, result.output
    d = json.loads(result.stdout)
    assert d["assessments"] == []
    assert d["errors"] == []
    result = runner.invoke(app, ["--format", "json", "scan", "long-call", "--symbol", "NOPE"])
    assert result.exit_code == 1, result.output
    assert json.loads(result.stdout)["errors"]


def test_long_call_configuration_environment_overrides(tmp_path: Path) -> None:
    from traderadar.config import load_settings

    p = tmp_path / "config.yaml"
    p.write_text("long_call:\n  min_relative_volume: 2.0\n")
    settings = load_settings(
        p,
        project_root=tmp_path,
        environ={
            "TRADERADAR_LONG_CALL": '{"min_relative_volume": 2.5}',
            "TRADERADAR_CONTEXT_TOUCH_BAND_PCT": "0.8",
        },
    )
    assert settings.long_call.min_relative_volume == 2.5
    assert settings.context_touch_band_pct == 0.8
    with pytest.raises(Exception, match="JSON"):
        load_settings(project_root=tmp_path, environ={"TRADERADAR_LONG_CALL": "bad"})


def test_disabled_setup_is_configuration_error(runner: CliRunner, tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("long_call:\n  enabled_setups: [CORE_EMA20_PULLBACK]\n")
    result = runner.invoke(
        app,
        [
            "--config",
            str(config),
            "--format",
            "json",
            "scan",
            "long-call",
            "--setup",
            "TACTICAL_VOLUME_BREAKOUT",
        ],
    )
    assert result.exit_code == 2, result.output
    assert "disabled" in json.loads(result.stdout)["error"]
