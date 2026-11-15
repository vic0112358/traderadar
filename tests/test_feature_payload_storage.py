from datetime import date

import pytest
from sqlalchemy import inspect

from traderadar.db.database import create_db_engine, session_scope, upgrade_database
from traderadar.db.models import Security
from traderadar.features import repository as store

PAYLOAD = {"values": {"rsi": {"status": "READY", "value": 55.5}}, "note": "x"}


@pytest.fixture
def engine(tmp_path):
    path = tmp_path / "cache.db"
    upgrade_database(path)
    engine = create_db_engine(path)
    with session_scope(engine) as session:
        session.add(Security(symbol="ABC", listing_status="ACTIVE"))
    yield engine
    engine.dispose()


def save(session, payload=PAYLOAD, input_fingerprint="in1"):
    return store.save(
        session,
        security_id=1,
        provider="yfinance",
        timeframe="1d",
        session_date=date(2026, 10, 30),
        version="v1",
        config_fingerprint="cfg1",
        input_fingerprint=input_fingerprint,
        computed_at="2026-11-01T01:30:00-04:00",
        payload=payload,
    )


def test_matching_unchanged_by_encoding(engine):
    with session_scope(engine) as session:
        assert save(session)
    with session_scope(engine) as session:
        found = store.matching(session, 1, "yfinance", "1d", date(2026, 10, 30), "cfg1", "in1")
        assert found is not None
        assert (found.config_fingerprint, found.input_fingerprint) == ("cfg1", "in1")
        assert store.matching(session, 1, "yfinance", "1d", date(2026, 10, 30), "cfg1", "x") is None
        assert not save(session)  # dedup still keyed on the unencoded fingerprints


def test_saved_payload_round_trips(engine):
    with session_scope(engine) as session:
        save(session)
    with session_scope(engine) as session:
        row = store.latest(session, 1, "yfinance", "1d")
        assert row.payload_z is not None
        assert store.payload_of(row) == PAYLOAD
    with engine.connect() as conn:
        columns = {c["name"] for c in inspect(conn).get_columns("feature_snapshots")}
    assert "payload" not in columns
