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
