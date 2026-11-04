from pathlib import Path

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from traderadar.db.database import (
    create_db_engine,
    database_status,
    session_scope,
    upgrade_database,
)
from traderadar.db.models import Security


def test_engine_construction_and_missing_status_do_not_write(tmp_path: Path) -> None:
    database = tmp_path / "missing" / "database.sqlite3"
    engine = create_db_engine(database)
    try:
        assert not database.parent.exists()
        status = database_status(database)
        assert status["exists"] is False
        assert status["revision"] is None
        assert not database.parent.exists()
    finally:
        engine.dispose()


def test_upgrade_is_idempotent_and_preserves_rows(tmp_path: Path) -> None:
    database = tmp_path / "data" / "database.sqlite3"
    upgrade_database(database)
    engine = create_db_engine(database)
    try:
        with session_scope(engine) as session:
            session.add(Security(symbol="AAPL", exchange="NASDAQ"))
        first = database_status(database)
        upgrade_database(database)
        second = database_status(database)
        assert first == second
        assert second["revision"] == second["head"]
        assert second["up_to_date"] is True
        assert {
            "securities",
            "alembic_version",
            "daily_prices",
            "price_revisions",
            "provider_identifiers",
            "symbol_assignments",
            "universe_membership",
            "universe_membership_events",
            "refresh_log",
            "eligibility_assessments",
            "feature_snapshots",
            "strategy_candidates",
            "strategy_observations",
        } == set(inspect(engine).get_table_names())
        with session_scope(engine) as session:
            assert session.query(Security).one().symbol == "AAPL"
    finally:
        engine.dispose()


def test_sqlite_connections_enable_foreign_keys_wal_and_busy_timeout(tmp_path: Path) -> None:
    database = tmp_path / "database.sqlite3"
    upgrade_database(database)
    engine = create_db_engine(database, busy_timeout_ms=2345)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("PRAGMA foreign_keys")) == 1
            assert connection.scalar(text("PRAGMA journal_mode")) == "wal"
            assert connection.scalar(text("PRAGMA busy_timeout")) == 2345
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE parent (id INTEGER PRIMARY KEY)"))
            connection.execute(text("CREATE TABLE child (parent_id INTEGER REFERENCES parent(id))"))
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text("INSERT INTO child VALUES (99)"))
    finally:
        engine.dispose()


def test_session_scope_rolls_back_on_failure(tmp_path: Path) -> None:
    database = tmp_path / "database.sqlite3"
    upgrade_database(database)
    engine = create_db_engine(database)
    try:
        with pytest.raises(RuntimeError, match="abort"), session_scope(engine) as session:
            session.add(Security(symbol="ROLLBACK"))
            session.flush()
            raise RuntimeError("abort")
        with session_scope(engine) as session:
            assert session.query(Security).count() == 0
            session.add(Security(symbol="COMMIT"))
        with session_scope(engine) as session:
            assert session.query(Security).one().symbol == "COMMIT"
    finally:
        engine.dispose()


def test_security_symbols_are_nonunique_and_enums_are_constrained(tmp_path: Path) -> None:
    database = tmp_path / "database.sqlite3"
    upgrade_database(database)
    engine = create_db_engine(database)
    try:
        with session_scope(engine) as session:
            session.add_all([Security(symbol="SAME"), Security(symbol="SAME")])
        with session_scope(engine) as session:
            rows = session.query(Security).all()
            assert len(rows) == 2
            assert rows[0].id != rows[1].id
        for column in ("asset_type", "listing_status"):
            with pytest.raises(IntegrityError), session_scope(engine) as session:
                session.add(Security(symbol="BAD", **{column: "INVALID"}))
    finally:
        engine.dispose()


def test_deleted_security_identity_is_never_reused(tmp_path: Path) -> None:
    database = tmp_path / "database.sqlite3"
    upgrade_database(database)
    engine = create_db_engine(database)
    try:
        with session_scope(engine) as session:
            security = Security(symbol="OLD")
            session.add(security)
            session.flush()
            old_id = security.id
        with session_scope(engine) as session:
            security = session.get(Security, old_id)
            assert security is not None
            session.delete(security)
        with session_scope(engine) as session:
            replacement = Security(symbol="NEW")
            session.add(replacement)
            session.flush()
            assert replacement.id > old_id
    finally:
        engine.dispose()
