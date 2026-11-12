"""CLI contract for the reversal dataset and report commands."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from traderadar.cli import app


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
