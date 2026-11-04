"""M6 commands remain offline and preserve original watch links."""

import json
from datetime import date, datetime

import pytest
from typer.testing import CliRunner

from traderadar.cli import app
from traderadar.db.database import create_db_engine, session_scope
from traderadar.db.models import Security
from traderadar.strategies.repository import save
from traderadar.watches.models import Watch


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    assert runner.invoke(app, ["init"]).exit_code == 0
    engine = create_db_engine(tmp_path / ".traderadar/traderadar.sqlite3")
    with session_scope(engine) as session:
        session.add(Security(symbol="ABC", listing_status="ACTIVE"))
        session.flush()
        row, _ = save(
            session,
            security_id=1,
            profile="CORE",
            setup="CORE_EMA20_PULLBACK",
            strategy_version="v1",
            config_fingerprint="config",
            signal_session=date(2026, 10, 16),
            input_fingerprint="first",
            observed_at=datetime.fromisoformat("2026-10-16T17:00:00-04:00"),
            state="DEVELOPING",
            reconstructed=False,
            payload={"assessment": {}},
        )
        session.add(
            Watch(
                candidate_id=row.candidate_id,
                original_observation_id=row.id,
                state="DEVELOPING",
                payload={
                    "discovered_at": "2026-10-16T17:00:00-04:00",
                    "expires_at": "2026-10-23T17:00:00-04:00",
                },
            )
        )
    yield runner
    engine.dispose()


def test_options_help_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["options", "--help"])
    assert result.exit_code == 0, result.output
    assert "long-calls" in result.output
    assert "import-response" in result.output
    assert not list(tmp_path.iterdir())


def test_long_calls_resolves_frozen_watch(local, monkeypatch):
    def rank(session, security_id, asof, *, profile):
        assert security_id == 1 and profile == "CORE"
        return {"ranked": [{"contract_id": "a"}, {"contract_id": "b"}], "rejected": []}

    monkeypatch.setattr("traderadar.options.selection.rank_long_calls", rank)
    result = local.invoke(
        app,
        [
            "--format",
            "json",
            "options",
            "long-calls",
            "--watch-id",
            "1",
            "--asof",
            "2026-10-17T12:00:00-04:00",
            "--limit",
            "1",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["ranked_count"] == 2 and len(payload["ranked"]) == 1
    assert payload["source"]["thesis_id"] == "strategy-observation:1"
    assert payload["source"]["entry_ready"] is False


@pytest.mark.parametrize(
    "args",
    [
        ["--watch-id", "1", "--asof", "2026-10-24T12:00:00-04:00"],
        ["--watch-id", "1", "--asof", "2026-10-15T12:00:00-04:00"],
        ["--security-id", "999", "--asof", "2026-10-17T12:00:00-04:00"],
        ["--security-id", "1", "--asof", "2026-10-17T12:00:00"],
        ["--security-id", "1", "--watch-id", "1", "--asof", "2026-10-17T12:00:00-04:00"],
    ],
)
def test_selection_rejects_invalid_source(local, args):
    result = local.invoke(app, ["--format", "json", "options", "long-calls", *args])
    assert result.exit_code != 0
