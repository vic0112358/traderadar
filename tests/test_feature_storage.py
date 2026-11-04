from datetime import date

import pytest
from sqlalchemy import select

from traderadar.db.database import create_db_engine, session_scope, upgrade_database
from traderadar.db.models import FeatureObservation, Security
from traderadar.features import repository as store


@pytest.fixture
def engine(tmp_path):
    path = tmp_path / "cache.db"
    upgrade_database(path)
    engine = create_db_engine(path)
    with session_scope(engine) as session:
        session.add(Security(symbol="ABC", listing_status="ACTIVE"))
    yield engine
    engine.dispose()


def save(session, fingerprint="old", timeframe="1d", stamp="2026-11-01T01:30:00-04:00"):
    return store.save(
        session,
        security_id=1,
        provider="yfinance",
        timeframe=timeframe,
        session_date=date(2026, 10, 30),
        version="v1",
        config_fingerprint="config",
        input_fingerprint=fingerprint,
        computed_at=stamp,
        payload={"fingerprint": fingerprint},
    )


def test_immutable_dedup_and_timeframes(engine):
    with session_scope(engine) as session:
        assert save(session)
        assert not save(session)
        assert save(session, "corrected")
        assert save(session, timeframe="1w")
        rows = list(session.scalars(select(FeatureObservation)))
        assert len(rows) == 3
        assert rows[0].input_fingerprint == "old"
        assert store.materialized_dates(session, 1, "yfinance", "1d") == {date(2026, 10, 30)}


def test_latest_orders_aware_instants_during_fall_back(engine):
    with session_scope(engine) as session:
        save(session, "later", stamp="2026-11-01T01:10:00-05:00")
        save(session, "earlier", stamp="2026-11-01T01:50:00-04:00")
        assert store.latest(session, 1, "yfinance", "1d").input_fingerprint == "later"


def test_security_transaction_failure_does_not_discard_previous_commit(engine):
    with session_scope(engine) as session:
        save(session)
    with pytest.raises(RuntimeError), session_scope(engine) as session:
        save(session, "rolled_back")
        raise RuntimeError("calculation failed")
    with session_scope(engine) as session:
        assert len(store.observations(session, 1, "yfinance", "1d")) == 1


def test_upgrade_retains_existing_cache(tmp_path):
    from alembic import command
    from alembic.config import Config

    path = tmp_path / "old.db"
    engine = create_db_engine(path)
    config = Config()
    config.set_main_option("script_location", "src/traderadar/db/migrations")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0003_staged_ingestion")
    with session_scope(engine) as session:
        session.add(Security(symbol="KEEP", listing_status="ACTIVE"))
    upgrade_database(path)
    with session_scope(engine) as session:
        assert session.scalar(select(Security)).symbol == "KEEP"
        assert list(session.scalars(select(FeatureObservation))) == []
    engine.dispose()
