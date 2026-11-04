"""The additive watch migration retains prior data and uses frozen DDL."""

from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

from traderadar.db.database import upgrade_database


def test_watch_migration_additive_and_reversible(tmp_path):
    # A packaged upgrade creates the complete chain; exercise the final revision
    # independently in both directions with existing unrelated rows retained.
    path = tmp_path / "state.sqlite3"
    upgrade_database(path)
    migration = import_module("traderadar.db.migrations.versions.0009_watches")
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE retained_fixture (value TEXT NOT NULL)"))
        connection.execute(text("INSERT INTO retained_fixture VALUES ('kept')"))
        before = set(inspect(connection).get_table_names())
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
        removed = before - set(inspect(connection).get_table_names())
        assert removed, "Watch migration must own dedicated lifecycle tables"
        assert connection.scalar(text("SELECT value FROM retained_fixture")) == "kept"
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        assert before == set(inspect(connection).get_table_names())
        assert connection.scalar(text("SELECT value FROM retained_fixture")) == "kept"
        assert not connection.execute(text("PRAGMA foreign_key_check")).fetchall()
    engine.dispose()
