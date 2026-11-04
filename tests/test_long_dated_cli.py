"""Production commands enforce the cached gate without hidden Yahoo calls."""

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from typer.testing import CliRunner

from traderadar.cli import app
from traderadar.config import load_settings
from traderadar.db.database import create_db_engine, session_scope
from traderadar.db.models import DailyPrice, Security


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    assert runner.invoke(app, ["init"]).exit_code == 0
    engine = create_db_engine(tmp_path / ".traderadar/traderadar.sqlite3")
    now = datetime.now(ZoneInfo("America/New_York"))
    with session_scope(engine) as session:
        session.add(Security(id=1, symbol="ABC", listing_status="ACTIVE", asset_type="STOCK"))
        session.flush()
        session.add(
            DailyPrice(
                security_id=1,
                provider="yfinance",
                date=now.date(),
                open=100,
                high=101,
                low=99,
                close=100,
                volume=2000000,
                fetched_at=now.isoformat(),
            )
        )
    yield runner
    engine.dispose()


@pytest.mark.parametrize(
    "args", [["options", "eligibility", "--help"], ["options", "eligibility", "update", "--help"]]
)
def test_gate_help_does_not_write(tmp_path, monkeypatch, args):
    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(app, args).exit_code == 0
    assert not list(tmp_path.iterdir())


def test_unknown_gate_skips_compute_and_scan_without_provider_or_features(local, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Expensive or network work before eligibility")

    monkeypatch.setattr(
        "traderadar.options.long_dated.provider.YahooLongDatedProvider.expirations", forbidden
    )
    monkeypatch.setattr("traderadar.features.service.FeatureService._bars", forbidden)
    monkeypatch.setattr("traderadar.strategies.service.LongCallScanService._resolve", forbidden)
    status = local.invoke(
        app, ["--format", "json", "options", "eligibility", "status", "--symbol", "ABC"]
    )
    assert status.exit_code == 0, status.output
    assert json.loads(status.stdout)["counts"] == {"UNKNOWN": 1}
    features = local.invoke(
        app, ["--format", "json", "features", "compute", "--symbol", "ABC", "--option-gate"]
    )
    assert features.exit_code == 0, features.output
    assert json.loads(features.stdout)["computed"] == 0
    assert json.loads(features.stdout)["skipped"] == 1
    scan = local.invoke(
        app, ["--format", "json", "scan", "long-call", "--symbol", "ABC", "--option-gate"]
    )
    assert scan.exit_code == 0, scan.output
    payload = json.loads(scan.stdout)
    assert payload["evaluated"] == 6
    assert all(a["state"] == "NOT_EVALUABLE" for a in payload["assessments"])
    assert all(not rows for rows in payload["ranked_candidates"].values())


def test_update_then_status_uses_cache_and_zero_volume_is_not_failure(local, monkeypatch):
    from traderadar.options.long_dated.provider import YahooLongDatedProvider

    now = datetime.now(ZoneInfo("America/New_York"))
    expiry = (now.date() + timedelta(days=800)).isoformat()
    monkeypatch.setattr(YahooLongDatedProvider, "expirations", lambda *args: [expiry])
    monkeypatch.setattr(
        YahooLongDatedProvider,
        "calls",
        lambda *args: [
            {"contractSymbol": "fixture-call", "strike": 100, "openInterest": 150, "volume": 0}
        ],
    )
    updated = local.invoke(
        app, ["--format", "json", "options", "eligibility", "update", "--symbol", "ABC"]
    )
    assert updated.exit_code == 0, updated.output
    assert json.loads(updated.stdout)["counts"] == {"PASS": 1}

    def forbidden(*args, **kwargs):
        raise AssertionError("status must not call Yahoo")

    monkeypatch.setattr(YahooLongDatedProvider, "expirations", forbidden)
    monkeypatch.setattr(YahooLongDatedProvider, "calls", forbidden)
    cached = local.invoke(
        app, ["--format", "json", "options", "eligibility", "status", "--symbol", "ABC"]
    )
    assert cached.exit_code == 0, cached.output
    assert json.loads(cached.stdout)["counts"] == {"PASS": 1}


def test_gate_policy_environment_json(tmp_path):
    settings = load_settings(
        project_root=tmp_path,
        environ={"TRADERADAR_LONG_DATED_OPTIONS": '{"min_open_interest":250}'},
    )
    assert settings.long_dated_options.min_open_interest == 250
    assert settings.long_dated_options.min_days == 365
