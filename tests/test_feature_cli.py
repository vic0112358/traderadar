"""Offline CLI boundaries and argument validation."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from traderadar.cli import app


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CliRunner:
    monkeypatch.chdir(tmp_path)
    return CliRunner()


def test_feature_help_does_not_initialize_storage(runner: CliRunner, tmp_path: Path) -> None:
    result = runner.invoke(app, ["features", "--help"])
    assert result.exit_code == 0
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "args",
    [
        ["--all-cached", "--symbol", "AAPL"],
        ["--since", "yesterday"],
        ["--timeframe", "hourly"],
    ],
)
def test_invalid_feature_options(runner: CliRunner, args: list[str]) -> None:
    result = runner.invoke(app, ["--format", "json", "features", "compute", *args])
    assert result.exit_code == 2, result.output


def test_features_require_explicit_database_upgrade(runner: CliRunner, tmp_path: Path) -> None:
    result = runner.invoke(app, ["--format", "json", "features", "compute"])
    assert result.exit_code == 1
    assert "upgrade" in json.loads(result.stdout)["error"]
    assert not list(tmp_path.iterdir())


def test_empty_database_features_stay_offline(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("A feature command invoked a live provider")

    monkeypatch.setattr("traderadar.providers.yahoo.YFinanceProvider.fetch_daily_bars", forbidden)

    class CachedPassGate:
        def statuses(self, ids, *, asof=None):
            return {sid: {"status": "PASS", "reasons": []} for sid in ids}

    monkeypatch.setattr(
        "traderadar.options.long_dated.wiring.build_gate",
        lambda *args: CachedPassGate(),
    )
    monkeypatch.setattr(
        "traderadar.providers.nasdaq.NasdaqTraderProvider.fetch_listings", forbidden
    )
    assert runner.invoke(app, ["init"]).exit_code == 0
    for operation in ("compute", "status"):
        result = runner.invoke(
            app, ["--format", "json", "features", operation, "--timeframe", "both"]
        )
        assert result.exit_code == 0, result.output
        payload = json.loads(result.stdout)
        assert payload["symbols"] == []


def test_explicit_symbol_both_timeframes_and_reuse(
    runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import timedelta

    from sqlalchemy import func, select

    from traderadar.db.database import create_db_engine, session_scope
    from traderadar.db.models import DailyPrice, EligibilityAssessment, FeatureObservation, Security
    from traderadar.market.calendar import NYSECalendar

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("Provider call")

    monkeypatch.setattr("traderadar.providers.yahoo.YFinanceProvider.fetch_daily_bars", forbidden)

    class CachedPassGate:
        def statuses(self, ids, *, asof=None):
            return {sid: {"status": "PASS", "reasons": []} for sid in ids}

    monkeypatch.setattr(
        "traderadar.options.long_dated.wiring.build_gate",
        lambda *args: CachedPassGate(),
    )
    assert runner.invoke(app, ["init"]).exit_code == 0
    engine = create_db_engine(tmp_path / ".traderadar/traderadar.sqlite3")
    calendar = NYSECalendar()
    end = calendar.latest_completed_session()
    dates = calendar.sessions(end - timedelta(days=120), end)
    with session_scope(engine) as session:
        security = Security(symbol="LOW", asset_type="STOCK", listing_status="ACTIVE")
        session.add(security)
        session.flush()
        for i, day in enumerate(dates):
            close = 5 + i / 100
            session.add(
                DailyPrice(
                    security_id=security.id,
                    date=day,
                    provider="yfinance",
                    open=close,
                    high=close + 0.2,
                    low=close - 0.2,
                    close=close,
                    volume=100,
                    adjusted_close=None,
                    fetched_at="2026-10-11T12:00:00-04:00",
                )
            )
    arguments = [
        "--format",
        "json",
        "features",
        "compute",
        "--symbol",
        "LOW",
        "--timeframe",
        "both",
    ]
    first = runner.invoke(app, arguments)
    assert first.exit_code == 0, first.output
    payload = json.loads(first.stdout)
    assert payload["selected"] == 1
    assert payload["computed"] == 1
    assert payload["partial"] == 1
    second = runner.invoke(app, arguments)
    assert second.exit_code == 0, second.output
    assert json.loads(second.stdout)["reused"] == 1
    status = runner.invoke(
        app, ["--format", "json", "features", "status", "--symbol", "LOW", "--timeframe", "both"]
    )
    assert status.exit_code == 0, status.output
    frames = json.loads(status.stdout)["symbols"][0]["timeframes"]
    assert {f["timeframe"] for f in frames} == {"1d", "1w"}
    weekly = next(f for f in frames if f["timeframe"] == "1w")["snapshot"]
    assert not any(key.startswith("ema") for key in weekly["values"])
    with session_scope(engine) as session:
        assert session.scalar(select(func.count()).select_from(FeatureObservation)) == 2
        assert session.scalar(select(func.count()).select_from(EligibilityAssessment)) == 0
    engine.dispose()


def test_unknown_symbol_has_failure_exit(runner: CliRunner) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    result = runner.invoke(app, ["--format", "json", "features", "compute", "--symbol", "NOPE"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["failed"] == 1
