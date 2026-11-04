from datetime import date, datetime
from functools import partial

import pytest
from sqlalchemy import select

from traderadar.db.database import create_db_engine, session_scope, upgrade_database
from traderadar.db.models import EligibilityAssessment, FeatureObservation, Security
from traderadar.db.repository import apply_listings, upsert_bars
from traderadar.features.service import FeatureService
from traderadar.market.calendar import NYSECalendar

NOW = datetime.fromisoformat("2026-10-10T12:00:00-04:00")


@pytest.fixture
def setup(tmp_path):
    path = tmp_path / "cache.db"
    upgrade_database(path)
    engine = create_db_engine(path)
    factory = partial(session_scope, engine)
    calendar = NYSECalendar()
    days = calendar.sessions(date(2026, 8, 3), date(2026, 10, 9))
    bars = [
        dict(
            session_date=d,
            open=10 + i,
            high=11 + i,
            low=9 + i,
            close=10 + i,
            volume=100,
            adjusted_close=10 + i,
        )
        for i, d in enumerate(days)
    ]
    with factory() as session:
        apply_listings(
            session, [dict(symbol="ABC", exchange="NASDAQ", asset_type="stock")], "test", NOW
        )
        sid = session.scalar(select(Security)).id
        upsert_bars(session, sid, bars, "yfinance", NOW)
    service = FeatureService(factory, calendar, clock=lambda: NOW)
    yield service, factory, sid, bars
    engine.dispose()


def test_explicit_fail_partial_offline_reuse_and_eligibility_unchanged(setup, monkeypatch):
    service, factory, sid, bars = setup
    assert service.compute()["selected"] == 0  # below volume threshold
    first = service.compute(["ABC"], timeframe="both")
    assert first["computed"] == 1 and first["partial"] == 1 and first["failed"] == 0
    import traderadar.features.service as module

    monkeypatch.setattr(module, "compute_series", lambda *_: pytest.fail("unchanged recomputation"))
    assert service.compute(["ABC"], timeframe="both")["reused"] == 1
    assert all(
        f["status"] == "CURRENT"
        for f in service.status(["ABC"], timeframe="both")["symbols"][0]["timeframes"]
    )
    with factory() as session:
        assert list(session.scalars(select(EligibilityAssessment))) == []
        assert len(list(session.scalars(select(FeatureObservation)))) == 2


def test_revision_replaces_materialized_suffix_and_retains_audit(setup):
    service, factory, sid, bars = setup
    assert service.compute(["ABC"], since=date(2026, 10, 5), timeframe="both")["failed"] == 0
    with factory() as session:
        before = list(session.scalars(select(FeatureObservation)))
        old = {r.id: r.input_fingerprint for r in before}
        count = len(old)
        revised = dict(bars[5], high=99)
        upsert_bars(session, sid, [revised], "yfinance", NOW)
    assert all(
        f["outdated"] for f in service.status(["ABC"], timeframe="both")["symbols"][0]["timeframes"]
    )
    assert service.compute(["ABC"], timeframe="both")["computed"] == 1
    with factory() as session:
        rows = list(session.scalars(select(FeatureObservation)))
        assert len(rows) == count * 2
        assert {r.id: r.input_fingerprint for r in rows if r.id in old} == old


def test_append_leaves_previously_materialized_prefix_unchanged(setup):
    service, factory, sid, bars = setup
    # Initial history ends one session early, then append the final bar.
    from traderadar.db.models import DailyPrice

    with factory() as session:
        row = session.scalar(select(DailyPrice).where(DailyPrice.date == bars[-1]["session_date"]))
        session.delete(row)
    service.compute(["ABC"], since=date(2026, 10, 5))
    with factory() as session:
        before = list(session.scalars(select(FeatureObservation)))
        count = len(before)
        upsert_bars(session, sid, [bars[-1]], "yfinance", NOW)
    assert service.compute(["ABC"])["failed"] == 0
    with factory() as session:
        assert len(list(session.scalars(select(FeatureObservation)))) == count + 1


def test_symbol_errors_do_not_undo_successful_security(setup):
    service, factory, sid, bars = setup
    report = service.compute(["ABC", "MISSING"])
    assert report["failed"] == 1 and report["computed"] == 1
    with factory() as session:
        assert len(list(session.scalars(select(FeatureObservation)))) == 1
    with pytest.raises(ValueError, match="cannot be combined"):
        service.compute(["ABC"], all_cached=True)


def test_reverted_revision_reuses_original_audit_snapshot(setup):
    service, factory, sid, bars = setup
    service.compute(["ABC"])
    with factory() as session:
        upsert_bars(session, sid, [dict(bars[4], high=99)], "yfinance", NOW)
    service.compute(["ABC"])
    with factory() as session:
        upsert_bars(session, sid, [bars[4]], "yfinance", NOW)
    assert service.status(["ABC"])["symbols"][0]["timeframes"][0]["status"] == "CURRENT"
    assert service.compute(["ABC"])["reused"] == 1
    with factory() as session:
        assert len(list(session.scalars(select(FeatureObservation)))) == 2


def test_empty_complete_week_is_partial_and_stale(setup):
    service, factory, sid, bars = setup
    from traderadar.db.models import DailyPrice

    with factory() as session:
        for row in session.scalars(select(DailyPrice)):
            if row.date != date(2026, 10, 9):
                session.delete(row)
    result = service.compute(["ABC"], timeframe="both")
    assert result["failed"] == 0
    weekly = result["symbols"][0]["timeframes"][1]
    assert weekly["partial"] and weekly["stale"]
    assert weekly["latest_session"] is None
    assert weekly["expected_session"] == "2026-10-09"
    status = service.status(["ABC"], timeframe="both")
    assert status["symbols"][0]["timeframes"][1]["status"] == "MISSING"
    assert status["symbols"][0]["timeframes"][1]["stale"]


def test_real_calculation_failure_rolls_back_only_affected_security(setup, monkeypatch):
    service, factory, sid, bars = setup
    with factory() as session:
        session.add(Security(symbol="BAD", listing_status="ACTIVE"))
        session.flush()
        bad_id = session.scalar(select(Security).where(Security.symbol == "BAD")).id
        upsert_bars(session, bad_id, [dict(bars[0], close=10.5)], "yfinance", NOW)
    import traderadar.features.service as module

    original = module.compute_series

    def fail_bad(inputs, config, **kwargs):
        if inputs[0].close == 10.5:
            raise RuntimeError("bad numerical input")
        return original(inputs, config, **kwargs)

    monkeypatch.setattr(module, "compute_series", fail_bad)
    report = service.compute(["ABC", "BAD"])
    assert report["computed"] == 1 and report["failed"] == 1
    with factory() as session:
        rows = list(session.scalars(select(FeatureObservation)))
        assert len(rows) == 1 and rows[0].security_id == sid
    monkeypatch.setattr(module, "compute_series", original)
    assert service.compute(["ABC", "BAD"])["failed"] == 0


def test_filtered_service_outputs_equal_full_initialized_history(setup, monkeypatch):
    service, factory, sid, bars = setup
    import traderadar.features.service as module

    original = module.compute_series
    calls = []

    def verify_selected(inputs, config, **kwargs):
        outputs = original(inputs, config, **kwargs)
        full = original(
            inputs, config, calendar=service.calendar, daily_bars=kwargs.get("daily_bars")
        )
        wanted = kwargs["output_dates"]
        assert [s.model_dump() for s in outputs] == [
            s.model_dump() for s in full if s.session_date in wanted
        ]
        calls.append((len(inputs), len(outputs), wanted))
        return outputs

    monkeypatch.setattr(module, "compute_series", verify_selected)
    assert service.compute(["ABC"], timeframe="both")["failed"] == 0
    assert len(calls) == 2
    assert all(count == 1 and history > count for history, count, _ in calls)
    calls.clear()
    assert service.compute(["ABC"], since=date(2026, 10, 5))["failed"] == 0
    assert calls[0][1] == 5
    assert min(calls[0][2]) == date(2026, 10, 5)
