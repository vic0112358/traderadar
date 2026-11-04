from datetime import date, datetime, timedelta

import pytest

from traderadar.db.database import create_db_engine, session_scope, upgrade_database
from traderadar.db.models import Security
from traderadar.models.trade_thesis import ThesisDraft
from traderadar.strategies import repository
from traderadar.strategies.contracts import CandidateAssessment, ScanReport
from traderadar.watches import service

NOW = datetime.fromisoformat("2026-10-09T17:00:00-04:00")


@pytest.fixture
def factory(tmp_path):
    path = tmp_path / "watch.db"
    upgrade_database(path)
    engine = create_db_engine(path)
    with session_scope(engine) as session:
        session.add(Security(symbol="ABC", listing_status="ACTIVE"))
    yield lambda: session_scope(engine)
    engine.dispose()


def observation(
    session,
    *,
    now=NOW,
    state="DEVELOPING",
    close=100,
    invalidation=90,
    fingerprint="original",
    signal=date(2026, 10, 9),
    reconstructed=False,
    setup="CORE_EMA20_PULLBACK",
):
    a = CandidateAssessment(
        security_id=1,
        symbol="ABC",
        profile="CORE",
        setup=setup,
        state=state,
        score_contract="v1",
        signal_session=signal,
        thesis=ThesisDraft(
            security_id=1,
            profile="CORE",
            setup=setup,
            signal_spot=100,
            invalidation_price=invalidation,
        ),
    )
    row, _ = repository.save(
        session,
        security_id=1,
        profile="CORE",
        setup=setup,
        strategy_version="v1",
        config_fingerprint="config",
        signal_session=signal,
        input_fingerprint=fingerprint,
        observed_at=now,
        state=state,
        reconstructed=reconstructed,
        payload={
            "assessment": a.model_dump(mode="json"),
            "daily_snapshot": {
                "session_date": signal.isoformat(),
                "adjustment_version": "split",
                "calculation_version": "features1",
                "configuration_fingerprint": "fcfg",
                "values": {"close": {"value": close, "status": "READY"}},
            },
        },
    )
    a.observation_id, a.candidate_id = row.id, row.candidate_id
    return a


def report(*assessments):
    return ScanReport(
        expected_session=assessments[0].signal_session,
        strategy_version="v1",
        assessments=list(assessments),
    )


def test_dedup_restart_frozen_and_corrections(factory):
    with factory() as s:
        a = observation(s)
        assert service.consume_report(s, report(a), now=NOW)["created"] == 1
        original = service.list_watches(s)[0]
        assert service.consume_report(s, report(a), now=NOW)["ignored"] == 1
    with factory() as s:
        corrected = observation(
            s, state="TECHNICAL_CONFIRMATION", close=90, invalidation=95, fingerprint="equal"
        )
        service.consume_report(s, report(corrected), now=NOW)
        watch = service.show(s, original["id"])
        assert watch["state"] == "TECHNICAL_CONFIRMED"
        assert watch["invalidation_price"] == 90
        assert watch["expires_at"] == original["expires_at"]
        regression = observation(s, fingerprint="regress")
        service.consume_report(s, report(regression), now=NOW)
        service.consume_report(s, report(corrected), now=NOW)
        assert len(service.alerts(s)) == 2
        breached = observation(s, close=89, invalidation=80, fingerprint="breach")
        service.consume_report(s, report(breached), now=NOW)
        assert service.show(s, original["id"])["state"] == "INVALIDATED"


def test_independent_setup_no_setup_reconstruction_and_future(factory):
    with factory() as s:
        rows = [
            observation(s),
            observation(s, setup="CORE_EMA50_PULLBACK"),
            observation(s, fingerprint="no", state="NO_SETUP"),
            observation(s, fingerprint="reconstructed", reconstructed=True),
            observation(s, fingerprint="future", now=NOW + timedelta(hours=1)),
        ]
        result = service.consume_report(s, report(*rows), now=NOW)
        assert result["created"] == 2
        assert len(service.list_watches(s)) == 2
        assert {w["state"] for w in service.list_watches(s)} == {"WATCHING", "DEVELOPING"}


def test_stale_warning_and_close_rearm(factory):
    with factory() as s:
        a = observation(s)
        watch = service.add(s, a.observation_id, now=NOW)
        stale = observation(s, fingerprint="stale", close=1, state="NOT_EVALUABLE")
        service.consume_report(s, report(stale), now=NOW)
        assert service.show(s, watch["id"])["state"] == "DEVELOPING"
        service.close(s, watch["id"], now=NOW)
        assert service.consume_report(s, report(a), now=NOW)["created"] == 0
        later = datetime.fromisoformat("2026-10-12T17:00:00-04:00")
        b = observation(s, signal=date(2026, 10, 12), now=later, fingerprint="later")
        assert service.consume_report(s, report(b), now=later)["created"] == 1


def test_dst_expiry_and_no_duplicate_restart(factory):
    now = datetime.fromisoformat("2026-10-30T17:00:00-04:00")
    with factory() as s:
        a = observation(s, now=now, signal=date(2026, 10, 30))
        watch = service.add(s, a.observation_id, now=now)
        assert watch["expires_at"] == "2026-11-06T17:00:00-05:00"
        deadline = datetime.fromisoformat(watch["expires_at"])
        assert service.expire(s, now=deadline)["expired"] == 1
        assert service.expire(s, now=deadline)["expired"] == 0
        with pytest.raises(ValueError, match="strictly later|current"):
            service.add(s, a.observation_id, now=deadline)


def test_rollback_and_invalid_manual_days(factory):
    with pytest.raises(RuntimeError), factory() as s:
        a = observation(s)
        service.add(s, a.observation_id, now=NOW)
        raise RuntimeError("rollback")
    with factory() as s:
        assert service.list_watches(s, include_terminal=True) == []
        with pytest.raises(ValueError, match="positive"):
            service.add(s, 999, days=0, now=NOW)


def test_reverse_correction_and_older_sessions_do_not_regress(factory):
    with factory() as s:
        old = observation(s)
        latest = observation(
            s,
            fingerprint="corrected",
            state="TECHNICAL_CONFIRMATION",
            now=NOW + timedelta(minutes=1),
        )
        service.consume_report(s, report(latest), now=NOW + timedelta(minutes=2))
        assert (
            service.consume_report(s, report(old), now=NOW + timedelta(minutes=2))["ignored"] == 1
        )
        assert service.list_watches(s)[0]["state"] == "TECHNICAL_CONFIRMED"
        older = observation(s, signal=date(2026, 10, 8), fingerprint="older")
        assert (
            service.consume_report(s, report(older), now=NOW + timedelta(minutes=2))["ignored"] == 1
        )


def test_expired_watch_rearms_on_first_fresh_later_report(factory):
    with factory() as s:
        first = observation(s)
        service.add(s, first.observation_id, now=NOW)
        later = NOW + timedelta(days=7)
        new = observation(s, now=later, signal=date(2026, 10, 16), fingerprint="new-week")
        result = service.consume_report(s, report(new), now=later)
        assert result["expired"] == result["created"] == 1
        assert service.consume_report(s, report(new), now=later)["ignored"] == 1
        assert len(service.list_watches(s, include_terminal=True)) == 2


def test_feature_contract_drift_cannot_invalidate(factory):
    from traderadar.db.models import StrategyObservation

    with factory() as s:
        first = observation(s)
        watch = service.add(s, first.observation_id, now=NOW)
        drift = observation(s, close=1, fingerprint="feature-contract-drift")
        row = s.get(StrategyObservation, drift.observation_id)
        payload = dict(row.payload)
        payload["daily_snapshot"] = {
            **payload["daily_snapshot"],
            "calculation_version": "features2",
        }
        row.payload = payload
        service.consume_report(s, report(drift), now=NOW)
        result = service.show(s, watch["id"])
        assert result["state"] == "DEVELOPING"
        assert result["observations"][-1]["reason"] == "FEATURE_CONTRACT_CHANGED"


def test_future_signal_cannot_advance_causal_watermark(factory):
    with factory() as s:
        first = observation(s)
        watch = service.add(s, first.observation_id, now=NOW)
        future = observation(s, signal=date(2026, 10, 12), fingerprint="future-session")
        assert service.consume_report(s, report(future), now=NOW)["ignored"] == 1
        result = service.show(s, watch["id"])
        assert result["last_signal_session"] == "2026-10-09"
        assert len(result["observations"]) == 1
