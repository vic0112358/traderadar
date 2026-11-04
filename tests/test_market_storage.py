from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import select

from traderadar.db.database import create_db_engine, session_scope, upgrade_database
from traderadar.db.models import PriceRevision, Security, SymbolAssignment
from traderadar.db.repository import apply_listings, get_cached_bars, upsert_bars

STAMP = "2026-10-11T12:00:00-04:00"


@pytest.fixture
def engine(tmp_path: Path):
    path = tmp_path / "cache.db"
    upgrade_database(path)
    engine = create_db_engine(path)
    yield engine
    engine.dispose()


def listing(symbol="ABC", provider_id=None):
    return dict(symbol=symbol, exchange="NASDAQ", asset_type="stock", provider_id=provider_id)


def bar(close=10):
    return dict(
        session_date=date(2026, 10, 9),
        open=10,
        high=12,
        low=9,
        close=close,
        volume=100,
        adjusted_close=None,
    )


def test_prices_idempotent_revision_and_rollback(engine):
    with session_scope(engine) as session:
        apply_listings(session, [listing()], "list", STAMP)
        security = session.scalar(select(Security))
        sid = security.id
        assert upsert_bars(session, sid, [bar()], "prices", STAMP).inserted == 1
        assert upsert_bars(session, sid, [bar()], "prices", STAMP).unchanged == 1
        result = upsert_bars(session, sid, [bar(11)], "prices", STAMP)
        assert result.updated == 1
        assert result.earliest_revised_date == date(2026, 10, 9)
        assert session.scalar(select(PriceRevision)).previous_values["close"] == 10
    with pytest.raises(RuntimeError), session_scope(engine) as session:
        upsert_bars(session, sid, [bar(12)], "prices", STAMP)
        raise RuntimeError("rollback")
    with session_scope(engine) as session:
        assert get_cached_bars(session, sid, "prices")[0].close == 11
        assert len(list(session.scalars(select(PriceRevision)))) == 1


def test_partial_and_suspicious_listing_protection(engine):
    with session_scope(engine) as session:
        apply_listings(session, [listing(str(i)) for i in range(10)], "list", STAMP)
        result = apply_listings(session, [listing("0")], "list", STAMP, complete=True)
        assert result.removal_skipped
        assert all(s.listing_status == "ACTIVE" for s in session.scalars(select(Security)))
        apply_listings(session, [listing(str(i)) for i in range(8)], "list", STAMP, complete=False)
        assert all(s.listing_status == "ACTIVE" for s in session.scalars(select(Security)))
        result = apply_listings(
            session, [listing(str(i)) for i in range(8)], "list", STAMP, complete=True
        )
        assert result.deactivated == 2


def test_explicit_identity_rename_and_ticker_reuse(engine):
    with session_scope(engine) as session:
        apply_listings(session, [listing("OLD", "id1")], "list", STAMP)
        original = session.scalar(select(Security)).id
        apply_listings(session, [listing("NEW", "id1")], "list", STAMP)
        assert session.get(Security, original).symbol == "NEW"
        apply_listings(session, [listing("NEW", "id2")], "list", STAMP)
        assert len(list(session.scalars(select(Security)))) == 2
        history = list(
            session.scalars(
                select(SymbolAssignment).where(SymbolAssignment.security_id == original)
            )
        )
        assert [a.symbol for a in history] == ["OLD", "NEW"]
        assert history[0].valid_to == STAMP


def test_legacy_identity_attachment_and_membership_history(engine):
    from traderadar.db.models import UniverseMembershipEvent

    with session_scope(engine) as session:
        legacy = Security(symbol="LEGACY", exchange="NASDAQ")
        session.add(legacy)
        session.flush()
        sid = legacy.id
        apply_listings(session, [listing("LEGACY")], "list", STAMP)
        assert session.scalar(select(Security)).id == sid
        assert len(list(session.scalars(select(UniverseMembershipEvent)))) == 1
        # Legitimate smaller snapshot with four retained members can end a fifth membership.
        apply_listings(session, [listing(str(i)) for i in range(4)], "list", STAMP)
        apply_listings(session, [listing(str(i)) for i in range(4)], "list", STAMP, complete=True)
        assert session.get(Security, sid).listing_status == "INACTIVE"
        apply_listings(session, [listing("LEGACY")], "list", STAMP)
        # No stable identifier means a reappearing ticker gets a new, unverified identity.
        assert len(list(session.scalars(select(Security).where(Security.symbol == "LEGACY")))) == 2
        events = list(
            session.scalars(
                select(UniverseMembershipEvent).where(UniverseMembershipEvent.security_id == sid)
            )
        )
        assert [event.active for event in events] == [True, False]


def test_invalid_bars_roll_back_whole_transaction(engine):
    with session_scope(engine) as session:
        apply_listings(session, [listing()], "list", STAMP)
        sid = session.scalar(select(Security)).id
    with pytest.raises(ValueError), session_scope(engine) as session:
        bad = bar()
        bad["high"] = float("nan")
        upsert_bars(
            session, sid, [bar(), dict(bad, session_date=date(2026, 10, 8))], "prices", STAMP
        )
    with session_scope(engine) as session:
        assert get_cached_bars(session, sid, "prices") == []


def test_m1_upgrade_preserves_security_identity(tmp_path: Path):
    from importlib.resources import as_file, files

    from alembic import command
    from alembic.config import Config

    path = tmp_path / "m1.db"
    engine = create_db_engine(path)
    with as_file(files("traderadar").joinpath("db/migrations")) as migrations:
        config = Config()
        config.set_main_option("script_location", str(migrations))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0001_securities")
    with session_scope(engine) as session:
        legacy = Security(symbol="M1", exchange="NYSE", created_at=STAMP, updated_at=STAMP)
        session.add(legacy)
        session.flush()
        sid = legacy.id
    upgrade_database(path)
    with session_scope(engine) as session:
        legacy = session.get(Security, sid)
        assert legacy.symbol == "M1"
        assert legacy.created_at == STAMP
    engine.dispose()


@pytest.mark.parametrize("field", ["open", "high", "low", "close", "adjusted_close"])
def test_zero_prices_rejected_before_storage(engine, field):
    with session_scope(engine) as session:
        apply_listings(session, [listing()], "list", STAMP)
        sid = session.scalar(select(Security)).id
        invalid = bar()
        invalid[field] = 0
        with pytest.raises(ValueError, match=f"Invalid {field}"):
            upsert_bars(session, sid, [invalid], "prices", STAMP)
        assert get_cached_bars(session, sid, "prices") == []
