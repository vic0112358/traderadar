from datetime import date

import pytest
from sqlalchemy import func, select
from test_reversal_dataset import add_security

from traderadar.db.database import create_db_engine, session_scope, upgrade_database
from traderadar.db.models import ReversalSignalRow
from traderadar.reversal.dataset import build_dataset
from traderadar.reversal.signals import SIGNAL_NAMES
from traderadar.reversal.table import build_table


@pytest.fixture
def engine(tmp_path):
    path = tmp_path / "cache.db"
    upgrade_database(path)
    engine = create_db_engine(path)
    yield engine
    engine.dispose()


def _factory(engine):
    return lambda: session_scope(engine)


def _seed(engine):
    with session_scope(engine) as session:
        days = add_security(session, "AAA", [100.0 + (i % 7) for i in range(40)])
        add_security(session, "BBB", [50.0 + (i % 5) for i in range(40)])
    return days


def test_table_matches_snapshot_dataset(engine):
    days = _seed(engine)
    start, end = days[5], days[25]
    assert build_table(_factory(engine), start=start, end=end) > 0
    with session_scope(engine) as session:
        snap = build_dataset(session, start=start, end=end)
        table = build_dataset(session, start=start, end=end, source="table")
    assert snap and snap == table


def test_build_table_is_idempotent(engine):
    days = _seed(engine)
    first = build_table(_factory(engine), start=days[5], end=days[25])
    second = build_table(_factory(engine), start=days[5], end=days[25])
    assert first == second
    with session_scope(engine) as session:
        assert session.scalar(select(func.count()).select_from(ReversalSignalRow)) == first


def test_signal_row_columns_match_signal_names():
    cols = [c.name for c in ReversalSignalRow.__table__.columns]
    assert cols[cols.index(SIGNAL_NAMES[0]) :][: len(SIGNAL_NAMES)] == list(SIGNAL_NAMES)
    assert {
        "fwd_excess_10",
        "fwd_excess_20",
        "security_id",
        "provider",
        "session_date",
        "computed_at",
    } <= set(cols)


def test_unknown_source_rejected(engine):
    with session_scope(engine) as session, pytest.raises(ValueError):
        build_dataset(session, start=date(2025, 1, 6), end=date(2025, 1, 7), source="x")
