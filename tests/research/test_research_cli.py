"""Research CLI uses cached inputs, explicit identities, and the existing trial ledger."""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from traderadar.cli import app
from traderadar.db.database import create_db_engine, session_scope
from traderadar.db.models import Security
from traderadar.features.contracts import FeatureBar
from traderadar.market.calendar import NYSECalendar
from traderadar.research.contracts import BenchmarkMapping
from traderadar.validation.service import register


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CliRunner:
    monkeypatch.chdir(tmp_path)

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("Research invoked a live provider")

    monkeypatch.setattr("traderadar.providers.yahoo.YFinanceProvider.fetch_daily_bars", forbidden)
    monkeypatch.setattr(
        "traderadar.providers.nasdaq.NasdaqTraderProvider.fetch_listings", forbidden
    )
    return CliRunner()


@pytest.mark.parametrize("asset_type", ["STOCK", "ETF"])
def test_relative_uses_security_asset_type_and_completed_weekly_cache(
    runner: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    asset_type: str,
) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    engine = create_db_engine(tmp_path / ".traderadar/traderadar.sqlite3")
    with session_scope(engine) as session:
        subject = Security(symbol="SUB", asset_type=asset_type, listing_status="ACTIVE")
        benchmark = Security(symbol="BM", asset_type="ETF", listing_status="ACTIVE")
        session.add_all([subject, benchmark])
        session.flush()
        subject_id, benchmark_id = subject.id, benchmark.id
    engine.dispose()
    calendar = NYSECalendar()
    decision = date(2026, 5, 6)  # Wednesday: exclude the partial current week.
    dates = calendar.sessions(date(2025, 12, 1), decision)
    bars = [
        FeatureBar(
            session_date=day, open=100 + i, high=102 + i, low=98 + i, close=101 + i, volume=1000
        )
        for i, day in enumerate(dates)
    ]
    monkeypatch.setattr(
        "traderadar.quant_cli._observation",
        lambda *_: ({"security_id": subject_id, "signal_session": decision}, bars),
    )
    monkeypatch.setattr("traderadar.features.service.FeatureService._bars", lambda *_: bars)
    mapping = BenchmarkMapping(
        security_id=subject_id,
        benchmark_id=benchmark_id,
        role="market",
        asset_type=asset_type,
        version="fixture",
        effective_from=date(2020, 1, 1),
        known_at=datetime(2025, 1, 1, tzinfo=UTC),
        source="fixture",
        evidence_hash="fixture",
    )
    source = tmp_path / "mapping.json"
    source.write_text(json.dumps([mapping.model_dump(mode="json")]))
    result = runner.invoke(
        app,
        [
            "--format",
            "json",
            "research",
            "relative",
            "--observation-id",
            "1",
            "--run-id",
            "test",
            "--mapping",
            str(source),
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["coverage"]["asset_type"] == asset_type
    assert payload["metrics"]["market_excess_20"]["status"] == "READY"
    assert payload["metrics"]["weekly_market_excess_12"]["status"] == "READY"
    assert payload["metrics"]["weekly_market_excess_12"]["value"] == pytest.approx(0)
    assert payload["week_end"] == "2026-05-01"
    assert payload["availability_cutoff"].startswith("2026-05-06T20:00:00")


def test_breadth_cli_preserves_missing_members_and_writes_local_manifest(
    runner: CliRunner,
    tmp_path: Path,
) -> None:
    source = tmp_path / "breadth.json"
    cutoff = "2026-05-06T20:00:00+00:00"
    source.write_text(
        json.dumps(
            {
                "membership": {
                    "scope": "stocks",
                    "version": "v1",
                    "effective_from": "2020-01-01",
                    "known_at": cutoff,
                    "source": "fixture",
                    "evidence_hash": "x",
                    "history_complete": True,
                    "members": [
                        {"security_id": i, "effective_from": "2020-01-01", "known_at": cutoff}
                        for i in (1, 2)
                    ],
                },
                "returns": {"1": {"value": 0.2, "status": "READY", "end": "2026-05-06"}},
                "session": "2026-05-06",
                "cutoff": cutoff,
            }
        )
    )
    result = runner.invoke(
        app,
        [
            "--format",
            "json",
            "research",
            "breadth",
            "--run-id",
            "breadth-test",
            "--file",
            str(source),
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert (payload["expected_count"], payload["valid_count"], payload["positive_count"]) == (
        2,
        1,
        1,
    )
    assert payload["breadth"]["value"] is None
    assert (tmp_path / ".traderadar/research/runs/breadth-test.json").is_file()


def calibration_file(tmp_path: Path) -> Path:
    source = tmp_path / "calibration.json"
    source.write_text(
        json.dumps(
            {
                "observations": [],
                "protocol": {
                    "version": "fixture",
                    "feature_names": ["x"],
                    "train_end": "2025-03-01T00:00:00+00:00",
                    "validation_end": "2025-06-01T00:00:00+00:00",
                    "test_end": "2025-09-01T00:00:00+00:00",
                },
            }
        )
    )
    return source


def test_calibrate_refuses_unregistered_trial_before_artifact_write(
    runner: CliRunner,
    tmp_path: Path,
) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    source = calibration_file(tmp_path)
    result = runner.invoke(
        app,
        [
            "--format",
            "json",
            "research",
            "calibrate",
            "--file",
            str(source),
            "--trial",
            "arbitrary-string",
            "--asof",
            "2026-01-01T00:00:00+00:00",
        ],
    )
    assert result.exit_code == 1
    assert "registered ValidationTrial" in json.loads(result.stdout)["error"]
    assert not (tmp_path / ".traderadar/portfolio/calibration").exists()


def test_calibrate_uses_existing_registered_trial_and_preserves_insufficient_evidence(
    runner: CliRunner,
    tmp_path: Path,
) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    source = calibration_file(tmp_path)
    engine = create_db_engine(tmp_path / ".traderadar/traderadar.sqlite3")
    with session_scope(engine) as session:
        trial = register(
            session,
            {
                "hypothesis": "Calibration fixture",
                "dataset_manifest": {"coverage": "prospective"},
                "policy_hash": "fixture",
                "strategy_versions": ["frozen"],
                "folds": [
                    {
                        "train_start": "2024-01-01",
                        "train_end": "2024-03-01",
                        "test_start": "2024-04-01",
                        "test_end": "2024-05-01",
                    }
                ],
                "holdout_start": "2025-01-01",
                "holdout_end": "2025-09-01",
                "outcome_ids": [],
            },
            now=datetime(2024, 12, 1, tzinfo=UTC),
        )
        trial_id = trial.trial_id
    engine.dispose()
    result = runner.invoke(
        app,
        [
            "--format",
            "json",
            "research",
            "calibrate",
            "--file",
            str(source),
            "--trial",
            trial_id,
            "--asof",
            "2026-01-01T00:00:00+00:00",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["trial_id"] == trial_id
    assert payload["status"] == "INSUFFICIENT_EVIDENCE"
    assert payload["automatic_promotion"] is False
    files = list((tmp_path / ".traderadar/portfolio/calibration").glob("*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text())["record"]["trial_id"] == trial_id


def test_research_json_inputs_must_remain_project_local(
    runner: CliRunner,
    tmp_path: Path,
) -> None:
    result = runner.invoke(
        app,
        [
            "--format",
            "json",
            "research",
            "breadth",
            "--file",
            str(tmp_path.parent / "external.json"),
            "--run-id",
            "outside",
        ],
    )
    assert result.exit_code == 1
    assert "inside this project" in json.loads(result.stdout)["error"]
