"""The drop migration refuses unrepacked rows and removes the legacy column."""

from importlib import import_module

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

from traderadar.db.database import upgrade_database
from traderadar.features.payload_codec import encode_payload

MIGRATION = "traderadar.db.migrations.versions.0011_drop_json_payloads"
ROW = (
    "INSERT INTO feature_snapshots (security_id, provider, timeframe, session_date, version,"
    " config_fingerprint, input_fingerprint, computed_at, payload, payload_z)"
    " VALUES (1, 'yf', '1d', :d, 'v1', 'c', :fp, '2026-11-01T01:30:00-04:00', :p, :z)"
)


def _columns(connection) -> set[str]:
    return {c["name"] for c in inspect(connection).get_columns("feature_snapshots")}


def _with_legacy_column(tmp_path):
    path = tmp_path / "state.sqlite3"
    upgrade_database(path)
    migration = import_module(MIGRATION)
    engine = create_engine(f"sqlite:///{path}")
    connection = engine.connect()
    transaction = connection.begin()
    with Operations.context(MigrationContext.configure(connection)):
        migration.downgrade()
    assert "payload" in _columns(connection)
    connection.execute(
        text(
            "INSERT INTO securities (symbol, asset_type, listing_status, created_at, updated_at)"
            " VALUES ('A', 'STOCK', 'ACTIVE', '2026-01-01T00:00:00+00:00',"
            " '2026-01-01T00:00:00+00:00')"
        )
    )
    return engine, connection, transaction, migration


def _upgrade(connection, migration) -> None:
    with Operations.context(MigrationContext.configure(connection)):
        migration.upgrade()


def test_drop_refuses_unrepacked_rows(tmp_path) -> None:
    engine, connection, transaction, migration = _with_legacy_column(tmp_path)
    try:
        connection.execute(text(ROW), {"d": "2026-01-01", "fp": "a", "p": '{"x": 1}', "z": None})
        connection.execute(text(ROW), {"d": "2026-01-02", "fp": "b", "p": "null", "z": None})
        with pytest.raises(RuntimeError, match="2 feature snapshot"):
            _upgrade(connection, migration)
        assert "payload" in _columns(connection)
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()


def test_drop_removes_payload_column(tmp_path) -> None:
    from sqlalchemy.orm import Session

    from traderadar.db.models import FeatureObservation
    from traderadar.features.repository import payload_of

    engine, connection, transaction, migration = _with_legacy_column(tmp_path)
    try:
        connection.execute(
            text(ROW),
            {"d": "2026-01-01", "fp": "a", "p": '{"x": 1}', "z": encode_payload({"x": 1})},
        )
        _upgrade(connection, migration)
        assert "payload" not in _columns(connection)
        assert "payload_z" in _columns(connection)
        with Session(connection) as session:
            assert payload_of(session.query(FeatureObservation).one()) == {"x": 1}
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()


def test_downgrade_readds_nullable_payload_without_data(tmp_path) -> None:
    engine, connection, transaction, _migration = _with_legacy_column(tmp_path)
    try:
        column = next(
            c
            for c in inspect(connection).get_columns("feature_snapshots")
            if c["name"] == "payload"
        )
        assert column["nullable"] is True
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()


def test_drop_keeps_timeframe_check(tmp_path) -> None:
    engine, connection, transaction, migration = _with_legacy_column(tmp_path)
    try:
        _upgrade(connection, migration)
        sql = connection.scalar(
            text("SELECT sql FROM sqlite_master WHERE name = 'feature_snapshots'")
        )
        assert "timeframe IN" in sql
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()


SECURITY = (
    "INSERT INTO securities (symbol, asset_type, listing_status, created_at, updated_at)"
    " VALUES ('A', 'STOCK', 'ACTIVE', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
)
OBS_PAYLOAD = '{"daily_snapshot": {"x": 1}, "weekly_snapshot": {"x": 2}}'


def _db_at_0010(tmp_path, *, repacked: bool):
    import json

    from sqlalchemy import create_engine as make_engine

    path = tmp_path / "old.sqlite3"
    upgrade_database(path, revision="0010_compressed_payloads")
    engine = make_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        conn.execute(text(SECURITY))
        for i, day in enumerate(("2026-01-01", "2026-01-02"), start=1):
            conn.execute(
                text(ROW),
                {
                    "d": day,
                    "fp": f"f{i}",
                    "p": json.dumps({"x": i}),
                    "z": encode_payload({"x": i}) if repacked else None,
                },
            )
        conn.execute(
            text(
                "INSERT INTO strategy_candidates (candidate_id, security_id, profile, setup,"
                " strategy_version, config_fingerprint, created_at) VALUES"
                " ('c1', 1, 'CORE', 'CORE_EMA20_PULLBACK', 'v1', 'cf', '2026-01-01T00:00:00+00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO strategy_observations (candidate_id, signal_session,"
                " daily_feature_id, weekly_feature_id, input_fingerprint, observed_at, state,"
                " reconstructed, payload) VALUES ('c1', '2026-01-02', 1, 2, 'i',"
                " '2026-01-02T00:00:00+00:00', 'NO_SETUP', 0, :p)"
            ),
            {"p": OBS_PAYLOAD},
        )
    return path, engine


def test_upgrade_clears_observation_links_and_keeps_payload(tmp_path, caplog) -> None:
    import logging

    path, engine = _db_at_0010(tmp_path, repacked=True)
    try:
        with caplog.at_level(logging.INFO, logger="alembic.runtime.migration"):
            upgrade_database(path)
        assert "Cleared feature snapshot links on 1 strategy observation(s)" in caplog.text
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT daily_feature_id, weekly_feature_id, payload FROM strategy_observations"
                )
            ).one()
            assert row[0] is None and row[1] is None
            assert row[2] == OBS_PAYLOAD
            assert not conn.execute(text("PRAGMA foreign_key_check")).fetchall()
            assert "payload" not in _columns(conn)
            assert conn.scalar(text("SELECT COUNT(*) FROM feature_snapshots")) == 2
    finally:
        engine.dispose()


def test_abort_happens_before_any_change(tmp_path) -> None:
    from traderadar.errors import DatabaseError

    path, engine = _db_at_0010(tmp_path, repacked=False)
    try:
        with pytest.raises(DatabaseError, match="2 feature snapshot"):
            upgrade_database(path)
        with engine.connect() as conn:
            links = conn.execute(
                text("SELECT daily_feature_id, weekly_feature_id FROM strategy_observations")
            ).one()
            assert tuple(links) == (1, 2)
            assert "payload" in _columns(conn)
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == (
                "0010_compressed_payloads"
            )
    finally:
        engine.dispose()


def test_cli_upgrade_on_unrepacked_database_is_a_clean_error(tmp_path, monkeypatch) -> None:
    from typer.testing import CliRunner

    from traderadar.cli import app

    monkeypatch.chdir(tmp_path)
    path, engine = _db_at_0010(tmp_path, repacked=False)
    engine.dispose()
    result = CliRunner().invoke(app, ["--database-path", str(path), "db", "upgrade"])
    assert result.exit_code != 0
    assert isinstance(result.exception, SystemExit)
    assert "Traceback" not in result.output
    assert "2 feature snapshot" in result.output
