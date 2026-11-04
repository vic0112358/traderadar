"""The frozen 0007 DDL matches its original schema and retains populated parents."""

from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

from traderadar.db.models import Base
from traderadar.outcomes.models import OutcomeObservation, SignalEpisode
from traderadar.validation.models import ValidationTrial


def test_frozen_outcome_migration_matches_metadata_and_preserves_parents():
    migration = import_module("traderadar.db.migrations.versions.0007_outcomes_validation")
    engine = create_engine("sqlite://")
    tables = {model.__tablename__ for model in (SignalEpisode, OutcomeObservation, ValidationTrial)}
    with engine.begin() as connection:
        Base.metadata.create_all(
            connection, tables=[t for name, t in Base.metadata.tables.items() if name not in tables]
        )
        connection.execute(
            text(
                "INSERT INTO securities (symbol, asset_type, listing_status, "
                "created_at, updated_at) VALUES "
                "('KEPT', 'STOCK', 'ACTIVE', 'fixture', 'fixture')"
            )
        )
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        inspector = inspect(connection)
        for name in tables:
            expected = Base.metadata.tables[name]
            actual = {c["name"]: c for c in inspector.get_columns(name)}
            assert set(actual) == set(expected.columns.keys())
            assert {n: c["nullable"] for n, c in actual.items()} == {
                c.name: c.nullable for c in expected.columns
            }
            assert {i["name"] for i in inspector.get_indexes(name)} == {
                i.name for i in expected.indexes
            }
            assert {tuple(c["column_names"]) for c in inspector.get_unique_constraints(name)} == {
                tuple(c.name for c in constraint.columns)
                for constraint in expected.constraints
                if constraint.__class__.__name__ == "UniqueConstraint"
            }
        trial_fk = inspector.get_foreign_keys("validation_trials")
        assert trial_fk[0]["referred_columns"] == ["event_id"]
        index = next(
            i
            for i in inspector.get_indexes("validation_trials")
            if i["name"] == "uq_validation_registration"
        )
        assert index["unique"] and "REGISTERED" in str(index["dialect_options"]["sqlite_where"])
        assert connection.scalar(text("SELECT symbol FROM securities")) == "KEPT"
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
        assert connection.scalar(text("SELECT symbol FROM securities")) == "KEPT"
