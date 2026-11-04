import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from traderadar.cli import app


@pytest.mark.parametrize(
    "args",
    [
        ["universe", "--help"],
        ["data", "--help"],
        ["cache", "--help"],
    ],
)
def test_market_help_is_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    assert not list(tmp_path.iterdir())


def test_market_requires_explicit_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["--format", "json", "data", "sync"])
    assert result.exit_code == 1
    assert "upgrade" in json.loads(result.stdout)["error"]
    assert not list(tmp_path.iterdir())


def test_cli_sync_partial_failure_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    class Service:
        def sync(self, **kwargs: Any) -> dict[str, Any]:
            assert kwargs == {"symbols": ["AAPL"], "reconcile": True}
            return {"failed": 1, "succeeded": 0}

    class Engine:
        def dispose(self) -> None:
            pass

    monkeypatch.setattr("traderadar.cli._market_service", lambda settings: (Service(), Engine()))
    result = CliRunner().invoke(
        app, ["--format", "json", "data", "sync", "--symbol", "AAPL", "--reconcile"]
    )
    assert result.exit_code == 1
    assert json.loads(result.stdout)["failed"] == 1


def test_real_cache_status_never_calls_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(app, ["init"]).exit_code == 0

    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("cache status must not fetch provider data")

    monkeypatch.setattr(
        "traderadar.providers.nasdaq.NasdaqTraderProvider.fetch_listings", forbidden
    )
    monkeypatch.setattr("traderadar.providers.yahoo.YFinanceProvider.fetch_daily_bars", forbidden)
    result = CliRunner().invoke(app, ["--format", "json", "cache", "status"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["symbols"] == []
    assert not (tmp_path / ".traderadar/yfinance-cache").exists()


def test_forced_deep_requires_selected_symbols(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["--format", "json", "data", "sync", "--deep"])
    assert result.exit_code == 2
    assert "--symbol" in json.loads(result.stdout)["error"]
    assert not list(tmp_path.iterdir())


def test_forced_deep_passed_to_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    class Service:
        def sync(self, **kwargs: Any) -> dict[str, Any]:
            assert kwargs == {"symbols": ["SPY"], "reconcile": False, "force_deep": True}
            return {"failed": {}, "synced": []}

    class Engine:
        def dispose(self) -> None:
            pass

    monkeypatch.setattr("traderadar.cli._market_service", lambda settings: (Service(), Engine()))
    result = CliRunner().invoke(
        app, ["--format", "json", "data", "sync", "--symbol", "SPY", "--deep"]
    )
    assert result.exit_code == 0, result.output
