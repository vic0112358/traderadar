"""Latest-session screen universe loader."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from traderadar.cli import app
from traderadar.universe.screens import latest_screen_tickers

TSV = (
    "date\tscreen\ttickers\n"
    "2026-11-02\tOld Screen\tOLD,AAPL\n"
    "2026-11-03\tShock\taapl, msft ,BRK.B\n"
    "2026-11-03\tEmpty\t\n"
    "2026-11-03\tEtfs\tSPY,msft\n"
)


def test_latest_screen_tickers_unions_latest_date_only(tmp_path: Path) -> None:
    path = tmp_path / "screens.tsv"
    path.write_text(TSV, encoding="utf-8")
    assert latest_screen_tickers(path) == ["AAPL", "BRK.B", "MSFT", "SPY"]


def test_latest_screen_tickers_rejects_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "screens.tsv"
    path.write_text("date\tscreen\ttickers\n", encoding="utf-8")
    with pytest.raises(ValueError, match="No screen rows"):
        latest_screen_tickers(path)


def test_scan_screens_conflicts_with_symbol(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "screens.tsv"
    path.write_text(TSV, encoding="utf-8")
    result = CliRunner().invoke(
        app,
        ["--format", "json", "scan", "long-call", "--screens", str(path), "--symbol", "AAPL"],
    )
    assert result.exit_code == 2, result.output
    assert "--screens cannot be combined with --symbol" in result.output
