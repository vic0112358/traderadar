"""Watch commands remain local and scans hand off all persisted assessments."""

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from traderadar.cli import app
from traderadar.strategies.contracts import CandidateAssessment, ScanReport


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CliRunner:
    monkeypatch.chdir(tmp_path)
    return CliRunner()


@pytest.mark.parametrize("subcommand", [None, "list", "show", "add", "update", "close", "alerts"])
def test_help_has_no_storage_side_effects(
    runner: CliRunner, tmp_path: Path, subcommand: str | None
) -> None:
    args = ["watch"] + ([subcommand] if subcommand else []) + ["--help"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert not list(tmp_path.iterdir())


def test_offline_empty_watch_commands(runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Watch commands must remain offline")

    monkeypatch.setattr("traderadar.providers.yahoo.YFinanceProvider.fetch_daily_bars", forbidden)
    monkeypatch.setattr("traderadar.features.service.FeatureService.compute", forbidden)
    assert runner.invoke(app, ["init"]).exit_code == 0
    for args in (["list"], ["list", "--all"], ["alerts"], ["update"], ["update"]):
        result = runner.invoke(app, ["--format", "json", "watch", *args])
        assert result.exit_code == 0, result.output
        assert isinstance(json.loads(result.stdout), dict)


@pytest.mark.parametrize("args", [["add"], ["add", "--observation-id", "1", "--days", "0"]])
def test_manual_watch_requires_valid_observation_arguments(
    runner: CliRunner, args: list[str]
) -> None:
    assert runner.invoke(app, ["watch", *args]).exit_code == 2


def test_unknown_observation_is_operational_error(runner: CliRunner) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    result = runner.invoke(app, ["--format", "json", "watch", "add", "--observation-id", "9"])
    assert result.exit_code == 1, result.output
    assert json.loads(result.stdout)["error"]


def test_scan_limit_does_not_limit_watch_consumption(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from traderadar.strategies.service import LongCallScanService

    assessments = [
        CandidateAssessment(
            security_id=i,
            symbol=f"S{i}",
            profile="CORE",
            setup="CORE_EMA20_PULLBACK",
            state="DEVELOPING",
            score_contract="TEST",
            signal_session=date(2026, 10, 16),
            candidate_id=f"candidate-{i}",
            observation_id=i,
        )
        for i in (1, 2)
    ]
    report = ScanReport(
        expected_session=date(2026, 10, 16),
        strategy_version="TEST",
        assessments=assessments,
        ranked_candidates={"CORE:TEST": assessments[:1]},
    )
    seen = []

    def scan(self: Any, *args: Any, **kwargs: Any) -> ScanReport:
        assert kwargs["limit"] == 1
        return report

    def consume(settings: Any, source: ScanReport) -> dict[str, Any]:
        seen.extend(source.assessments)
        return {"created": 2}

    monkeypatch.setattr(LongCallScanService, "scan", scan)
    monkeypatch.setattr(
        "traderadar.quant_cli.capture_scan", lambda *a: SimpleNamespace(scan_id="s")
    )
    monkeypatch.setattr("traderadar.watches.cli.consume_scan", consume)
    assert runner.invoke(app, ["init"]).exit_code == 0
    result = runner.invoke(app, ["--format", "json", "scan", "long-call", "--limit", "1"])
    assert result.exit_code == 0, result.output
    assert seen == assessments
    assert json.loads(result.stdout)["watches"] == {"created": 2}


def test_scan_watch_storage_failure_is_operational_error(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    def failed(*args: Any, **kwargs: Any) -> Any:
        raise OperationalError("watch write", {}, Exception("failure"))

    assert runner.invoke(app, ["init"]).exit_code == 0
    monkeypatch.setattr("traderadar.watches.cli.consume_scan", failed)
    result = runner.invoke(app, ["--format", "json", "scan", "long-call"])
    assert result.exit_code == 1, result.output
    assert "failure" in json.loads(result.stdout)["error"]


@pytest.mark.parametrize(
    "drift",
    [
        None,
        "daily_config",
        "weekly_version",
        "missing",
        "migrated_links",
        "migrated_weekly_version",
        "no_weekly",
    ],
)
def test_update_expires_first_and_rescans_original_contract(
    monkeypatch: pytest.MonkeyPatch,
    drift: str | None,
) -> None:
    from contextlib import contextmanager

    from traderadar.db.models import Security, StrategyCandidate, StrategyObservation
    from traderadar.features.contracts import FeatureConfig
    from traderadar.features.engine import configuration_fingerprint
    from traderadar.strategies.config import LongCallConfig
    from traderadar.watches import cli, service

    feature_contract = FeatureConfig()
    snapshots = {
        key: {
            "configuration_fingerprint": configuration_fingerprint(
                feature_contract.model_copy(update={"timeframe": frame})
            ),
            "calculation_version": feature_contract.calculation_version,
            "adjustment_version": feature_contract.adjustment_version,
        }
        for key, frame in (("daily_snapshot", "1d"), ("weekly_snapshot", "1w"))
    }
    if drift == "daily_config":
        snapshots["daily_snapshot"]["configuration_fingerprint"] = "old"
    elif drift == "weekly_version":
        snapshots["weekly_snapshot"]["calculation_version"] = "old"
    elif drift == "missing":
        snapshots.pop("daily_snapshot")
    elif drift == "migrated_weekly_version":
        snapshots["weekly_snapshot"]["calculation_version"] = "old"
    elif drift == "no_weekly":
        snapshots["weekly_snapshot"] = None
    # Migration 0011 clears the link columns; the payload alone decides weekly presence.
    link = None if drift and drift.startswith("migrated") else 12
    original = LongCallConfig(min_relative_volume=2.3)
    candidate = SimpleNamespace(
        security_id=8,
        candidate_id="original-stream",
        profile="CORE",
        setup="CORE_EMA20_PULLBACK",
        config_fingerprint=original.fingerprint,
    )
    source = SimpleNamespace(
        payload={"strategy_config": original.model_dump(mode="json"), **snapshots},
        weekly_feature_id=link,
    )
    events: list[str] = []

    class FakeSession:
        def get(self, model: Any, identity: Any) -> Any:
            if model is StrategyCandidate:
                assert identity == "original-stream"
                return candidate
            if model is StrategyObservation:
                assert identity == 77  # Original watch evidence, not earliest stream observation.
                return source
            assert model is Security and identity == 8
            return SimpleNamespace(symbol="ABC")

    @contextmanager
    def scope(*args: Any) -> Any:
        yield FakeSession()

    def expire(*args: Any) -> dict[str, Any]:
        events.append("expire")
        return {"expired": 0}

    def active(*args: Any) -> list[dict[str, Any]]:
        assert events == ["expire"]
        return [{"candidate_id": "original-stream", "original_observation_id": 77}]

    class Scanner:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            assert kwargs["option_gate"] is cached_gate
            assert kwargs["config"] == original
            assert kwargs["feature_config"] == feature_contract
            assert kwargs["eligibility_settings"]["min_price"] == 5

        def scan(self, symbols: Any, **kwargs: Any) -> Any:
            events.append("scan")
            assert symbols == ["ABC"]
            assert kwargs == {
                "profile": "CORE",
                "setups": ["CORE_EMA20_PULLBACK"],
                "weekly_context": drift != "no_weekly",
            }
            return SimpleNamespace(assessments=[], errors=[])

    monkeypatch.setattr(cli, "database", scope)
    monkeypatch.setattr(cli, "session_scope", scope)
    monkeypatch.setattr(service, "expire", expire)
    monkeypatch.setattr(service, "list_watches", active)
    monkeypatch.setattr(service, "consume_report", lambda *args: {"updated": 0})
    monkeypatch.setattr("traderadar.cli._technical_config", lambda settings: feature_contract)
    monkeypatch.setattr("traderadar.strategies.service.LongCallScanService", Scanner)
    cached_gate = object()
    monkeypatch.setattr(
        "traderadar.options.long_dated.wiring.build_gate", lambda *args: cached_gate
    )
    settings = SimpleNamespace(
        min_price=5,
        min_average_volume=100,
        min_history_sessions=252,
        exclude_leveraged_inverse_etfs=True,
    )
    result = cli.update_watches(settings)
    if drift and drift not in ("migrated_links", "no_weekly"):
        assert events == ["expire"]
        assert "feature contract" in result["warnings"][0]["warning"]
        assert result["updates"] == []
    else:
        assert events == ["expire", "scan"]
        assert result["warnings"] == []
        assert result["updates"] == [{"updated": 0}]


def test_watch_update_scanner_errors_exit_nonzero_and_preserve_results(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    result_payload = {
        "expiration": {"expired": 1},
        "updates": [{"updated": 2}],
        "warnings": [],
        "errors": [{"symbol": "BAD", "status": "FAILED", "error": "cache read failed"}],
    }
    monkeypatch.setattr("traderadar.watches.cli.update_watches", lambda settings: result_payload)
    result = runner.invoke(app, ["--format", "json", "watch", "update"])
    assert result.exit_code == 1, result.output
    assert json.loads(result.stdout) == result_payload
