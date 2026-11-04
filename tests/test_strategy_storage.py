from datetime import date, datetime
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from traderadar.db.database import create_db_engine, session_scope, upgrade_database
from traderadar.db.models import FeatureObservation, Security, StrategyObservation
from traderadar.features import repository as features
from traderadar.strategies import repository as store


@pytest.fixture
def factory(tmp_path):
    path = tmp_path / "cache.db"
    upgrade_database(path)
    engine = create_db_engine(path)
    with session_scope(engine) as session:
        session.add(Security(symbol="ABC", listing_status="ACTIVE"))
    yield lambda: session_scope(engine)
    engine.dispose()


def save(session, dependency="old", **kwargs):
    return store.save(
        session,
        security_id=1,
        profile="CORE",
        setup="CORE_EMA20_PULLBACK",
        strategy_version="v1",
        config_fingerprint=kwargs.pop("config", "config"),
        signal_session=date(2026, 10, 9),
        input_fingerprint=dependency,
        observed_at=datetime.fromisoformat(kwargs.pop("stamp", "2026-11-01T01:30:00-04:00")),
        state="NOT_EVALUABLE",
        payload={"frozen": dependency},
        **kwargs,
    )


def test_fixed_namespace_and_profile_setup_config_identity():
    assert store.CANDIDATE_NAMESPACE == UUID("89654879-0be9-51d0-b6aa-df70c5110eed")
    first = store.candidate_id(1, "CORE", "CORE_EMA20_PULLBACK", "v1", "config")
    assert first == store.candidate_id(1, "CORE", "CORE_EMA20_PULLBACK", "v1", "config")
    assert first != store.candidate_id(1, "CORE", "CORE_EMA50_PULLBACK", "v1", "config")
    assert first != store.candidate_id(1, "TACTICAL", "CORE_EMA20_PULLBACK", "v1", "config")
    assert first != store.candidate_id(1, "CORE", "CORE_EMA20_PULLBACK", "v1", "new")


def test_restart_correction_revert_and_null_feature(factory):
    with factory() as session:
        old, added = save(session)
        old_id, identity = old.id, old.candidate_id
        assert added and old.daily_feature_id is None
    with factory() as session:
        assert save(session, "correction")[1]
        reverted, added = save(session)
        assert not added and reverted.id == old_id and reverted.payload == {"frozen": "old"}
        assert save(session, config="new")[0].candidate_id != identity
        assert len(list(session.scalars(select(StrategyObservation)))) == 3


def test_feature_fk_retention_and_timezone_ordering(factory):
    with factory() as session:
        features.save(
            session,
            security_id=1,
            provider="yfinance",
            timeframe="1d",
            session_date=date(2026, 10, 9),
            version="v1",
            config_fingerprint="cfg",
            input_fingerprint="input",
            computed_at="2026-10-10T12:00:00-04:00",
            payload={},
        )
        fid = session.scalar(select(FeatureObservation.id))
        first, _ = save(session, daily_feature_id=fid, stamp="2026-11-01T01:50:00-04:00")
        identity = first.candidate_id
        save(session, "later", daily_feature_id=fid, stamp="2026-11-01T01:10:00-05:00")
        assert store.latest(session, identity).input_fingerprint == "later"
    with pytest.raises(IntegrityError), factory() as session:
        session.delete(session.get(FeatureObservation, fid))
        session.flush()
    with factory() as session:
        assert session.get(FeatureObservation, fid) is not None


def test_failed_security_transaction_preserves_committed_peer(factory):
    with factory() as session:
        save(session)
    with pytest.raises(RuntimeError), factory() as session:
        save(session, "rollback")
        raise RuntimeError("failure")
    with factory() as session:
        assert len(list(session.scalars(select(StrategyObservation)))) == 1
