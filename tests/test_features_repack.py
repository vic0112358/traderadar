import json
from datetime import date, timedelta
from importlib import import_module

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import func, select, text
from typer.testing import CliRunner

from traderadar.db.database import create_db_engine, session_scope, upgrade_database
from traderadar.db.models import FeatureObservation, Security
from traderadar.features.payload_codec import decode_payload
from traderadar.features.repack import repack_payloads
from traderadar.features.repository import payload_of

ROWS = 7
INSERT = text(
    "INSERT INTO feature_snapshots (security_id, provider, timeframe, session_date, version,"
    " config_fingerprint, input_fingerprint, computed_at, payload)"
    " VALUES (1, 'yfinance', '1d', :d, 'v1', 'cfg', :fp, '2026-11-01T01:30:00-04:00', :p)"
)


def legacy_payloads(engine):
    with engine.connect() as conn:
        return {
            r[0]: json.loads(r[1])
            for r in conn.execute(text("SELECT id, payload FROM feature_snapshots"))
        }


@pytest.fixture
def engine(tmp_path):
    path = tmp_path / "cache.db"
    upgrade_database(path)
    engine = create_db_engine(path)
    with engine.begin() as conn:  # restore the legacy column the head schema no longer has
        with Operations.context(MigrationContext.configure(conn)):
            import_module("traderadar.db.migrations.versions.0011_drop_json_payloads").downgrade()
    with session_scope(engine) as session:
        session.add(Security(symbol="ABC", listing_status="ACTIVE"))
        session.flush()
        for i in range(ROWS):
            session.execute(
                INSERT,
                {
                    "d": str(date(2026, 1, 1) + timedelta(days=i)),
                    "fp": f"in{i}",
                    "p": json.dumps({"values": {"rsi": {"value": 50 + i}}, "i": i}),
                },
            )
    yield engine
    engine.dispose()


def factory(engine):
    return lambda: session_scope(engine)


def missing(engine):
    with session_scope(engine) as session:
        return session.scalar(
            select(func.count())
            .select_from(FeatureObservation)
            .where(FeatureObservation.payload_z.is_(None))
        )


class Interrupt(Exception):
    pass


def test_repack_resumes_after_interrupt(engine):
    def boom(_encoded):
        raise Interrupt

    with pytest.raises(Interrupt):
        repack_payloads(factory(engine), batch=3, after_batch=boom)
    assert missing(engine) == ROWS - 3  # first batch was committed on its own

    result = repack_payloads(factory(engine), batch=3)
    assert result == {"encoded": ROWS - 3, "skipped": 0, "remaining": 0}
    assert missing(engine) == 0

    again = repack_payloads(factory(engine), batch=3)
    assert again == {"encoded": 0, "skipped": 0, "remaining": 0}


def test_repack_dry_run_writes_nothing(engine):
    result = repack_payloads(factory(engine), batch=3, dry_run=True)
    assert result == {"encoded": 0, "skipped": 0, "remaining": ROWS}
    assert missing(engine) == ROWS


def test_repack_preserves_content(engine):
    before = legacy_payloads(engine)
    repack_payloads(factory(engine), batch=2)
    with session_scope(engine) as session:
        for row in session.scalars(select(FeatureObservation)):
            assert decode_payload(row.payload_z) == before[row.id]
            assert payload_of(row) == before[row.id]
    assert legacy_payloads(engine) == before  # legacy column untouched


def test_repack_encodes_rows_with_json_null_payload(engine):
    with session_scope(engine) as session:
        session.execute(text(INSERT.text.replace(":p)", "NULL)")), {"d": "2027-01-01", "fp": "nul"})
    result = repack_payloads(factory(engine), batch=3)
    assert result == {"encoded": ROWS + 1, "skipped": 0, "remaining": 0}
    with session_scope(engine) as session:
        row = session.scalar(
            select(FeatureObservation).where(FeatureObservation.input_fingerprint == "nul")
        )
        assert row.payload_z is not None
        assert payload_of(row) is None
    assert missing(engine) == 0
    assert repack_payloads(factory(engine), batch=3)["remaining"] == 0


def test_repack_is_a_noop_once_column_is_dropped(tmp_path):
    path = tmp_path / "head.db"
    upgrade_database(path)
    engine = create_db_engine(path)
    try:
        assert repack_payloads(factory(engine)) == {"encoded": 0, "skipped": 0, "remaining": 0}
    finally:
        engine.dispose()


def test_cli_repack_dry_run(tmp_path, monkeypatch):
    from traderadar.cli import app

    monkeypatch.chdir(tmp_path)
    db = tmp_path / "cli.db"
    upgrade_database(db)
    result = CliRunner().invoke(
        app, ["--database-path", str(db), "features", "repack", "--dry-run"]
    )
    assert result.exit_code == 0, result.output
