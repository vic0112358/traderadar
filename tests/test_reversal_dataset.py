from datetime import date, timedelta

import pytest

from traderadar.db.database import create_db_engine, session_scope, upgrade_database
from traderadar.db.models import DailyPrice, FeatureObservation, Security
from traderadar.features.payload_codec import encode_payload
from traderadar.reversal.dataset import build_dataset

START = date(2025, 1, 6)


@pytest.fixture
def engine(tmp_path):
    path = tmp_path / "cache.db"
    upgrade_database(path)
    engine = create_db_engine(path)
    yield engine
    engine.dispose()


def sessions(n):
    out, day = [], START
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def add_security(session, symbol, closes, snapshot_count=None):
    sec = Security(symbol=symbol, listing_status="ACTIVE")
    session.add(sec)
    session.flush()
    days = sessions(len(closes))
    for day, close in zip(days, closes, strict=True):
        session.add(
            DailyPrice(
                security_id=sec.id,
                date=day,
                provider="yfinance",
                open=close,
                high=close,
                low=close,
                close=close,
                volume=1000,
                fetched_at="2026-01-01T00:00:00+00:00",
            )
        )
    for day in days[: snapshot_count or len(closes)]:
        session.add(
            FeatureObservation(
                security_id=sec.id,
                provider="yfinance",
                timeframe="1d",
                session_date=day,
                version="v1",
                config_fingerprint="c",
                input_fingerprint="i",
                computed_at="2026-01-01T00:00:00+00:00",
                payload_z=encode_payload({"values": {}}),
            )
        )
    session.flush()
    return days


def row_for(rows, symbol, day):
    return next(r for r in rows if r.symbol == symbol and r.session == day)


def test_forward_return_absent_near_end_of_history(engine):
    with session_scope(engine) as session:
        closes = [100.0 + i for i in range(26)]  # t = index 10 has 15 sessions after
        days = add_security(session, "AAA", closes)
        rows = build_dataset(session, start=days[10], end=days[10])
    row = rows[0]
    assert row.fwd_excess_20 is None
    assert row.fwd_excess_10 is not None


def test_excess_return_subtracts_universe_mean(engine):
    with session_scope(engine) as session:
        a = [100.0] * 10 + [110.0]
        b = [100.0] * 10 + [104.0]
        days = add_security(session, "AAA", a)
        add_security(session, "BBB", b)
        rows = build_dataset(session, start=days[0], end=days[0])
    assert row_for(rows, "AAA", days[0]).fwd_excess_10 == pytest.approx(0.03)
    assert row_for(rows, "BBB", days[0]).fwd_excess_10 == pytest.approx(-0.03)


def test_relative_strength_ranks_within_date(engine):
    with session_scope(engine) as session:
        days = None
        for symbol, final in (("AAA", 101.0), ("BBB", 105.0), ("CCC", 109.0)):
            days = add_security(session, symbol, [100.0] * 20 + [final])
        rows = build_dataset(session, start=days[20], end=days[20])
    rs = {r.symbol: r.signals["relative_strength"] for r in rows}
    assert rs == {"AAA": 0.0, "BBB": 0.5, "CCC": 1.0}
