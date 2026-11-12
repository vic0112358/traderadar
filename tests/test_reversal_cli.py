"""CLI contract for the reversal dataset and report commands."""

import json
from datetime import date
from pathlib import Path

import pytest
from typer.testing import CliRunner

from traderadar.cli import app
from traderadar.validation.splits import Interval


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CliRunner:
    monkeypatch.chdir(tmp_path)
    for key in ("TRADERADAR_DATA_DIR", "TRADERADAR_DATABASE_PATH", "TRADERADAR_BUSY_TIMEOUT_MS"):
        monkeypatch.delenv(key, raising=False)
    return CliRunner()


def test_reversal_help_lists_commands(runner: CliRunner) -> None:
    result = runner.invoke(app, ["reversal", "--help"])
    assert result.exit_code == 0, result.output
    assert "dataset" in result.stdout
    assert "report" in result.stdout


def test_report_refuses_stale_database(runner: CliRunner, tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["--format", "json", "reversal", "report", "--start", "2023-01-02", "--end", "2024-12-31"],
    )
    assert result.exit_code == 1
    assert "upgrade" in json.loads(result.stdout)["error"]
    assert not list(tmp_path.iterdir())


def test_report_passes_horizon_through(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    seen = {}

    def fake_build_report(session, *, rows, trial_spec, horizon, now=None):
        seen["horizon"] = horizon
        return {"trial_id": "t"}

    monkeypatch.setattr("traderadar.reversal.dataset.build_dataset", lambda *a, **k: [])
    monkeypatch.setattr(
        "traderadar.reversal.fit.split_dates",
        lambda dates: (
            Interval(0, date(2024, 1, 1), date(2024, 6, 1)),
            Interval(1, date(2024, 7, 1), date(2024, 8, 1)),
        ),
    )
    monkeypatch.setattr("traderadar.reversal.report.build_report", fake_build_report)
    args = [
        "--format",
        "json",
        "reversal",
        "report",
        "--start",
        "2023-01-02",
        "--end",
        "2024-12-31",
    ]
    for h in ("10", "20"):
        result = runner.invoke(app, [*args, "--horizon", h])
        assert result.exit_code == 0, result.output
        assert seen["horizon"] == int(h)
    assert runner.invoke(app, [*args, "--horizon", "15"]).exit_code == 2
