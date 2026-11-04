from datetime import date, datetime, timedelta
from functools import partial

import pytest
from sqlalchemy import select

from traderadar.db.database import create_db_engine, session_scope, upgrade_database
from traderadar.db.models import (
    DailyPrice,
    EligibilityAssessment,
    FeatureObservation,
    Security,
    StrategyObservation,
)
from traderadar.db.repository import apply_listings, upsert_bars
from traderadar.features.service import FeatureService
from traderadar.market.calendar import NYSECalendar
from traderadar.strategies.contracts import ScanState
from traderadar.strategies.service import LongCallScanService

NOW = datetime.fromisoformat("2026-10-10T12:00:00-04:00")


@pytest.fixture
def setup(tmp_path):
    path = tmp_path / "cache.db"
    upgrade_database(path)
    engine = create_db_engine(path)
    factory = partial(session_scope, engine)
    calendar = NYSECalendar()
    days = calendar.sessions(date(2025, 1, 2), date(2026, 10, 9))
    bars = [
        dict(
            session_date=d,
            open=100 + i * 0.1,
            high=102 + i * 0.1,
            low=98 + i * 0.1,
            close=100 + i * 0.1,
            volume=2_000_000,
            adjusted_close=100 + i * 0.1,
        )
        for i, d in enumerate(days)
    ]
    with factory() as session:
        apply_listings(
            session, [dict(symbol="ABC", exchange="NASDAQ", asset_type="stock")], "test", NOW
        )
        sid = session.scalar(select(Security)).id
        upsert_bars(session, sid, bars, "yfinance", NOW)
    feature = FeatureService(factory, calendar, clock=lambda: NOW)
    scan = LongCallScanService(factory, calendar, clock=lambda: NOW)
    yield scan, feature, factory, sid, bars
    engine.dispose()


def test_missing_features_explained_and_selection_errors_isolated(setup):
    scan, feature, factory, sid, bars = setup
    report = scan.scan(["ABC", "UNKNOWN"])
    assert len(report.errors) == 1 and report.persisted == 6
    assert all(a.state == ScanState.NOT_EVALUABLE for a in report.assessments)
    assert any("features compute" in reason for a in report.assessments for reason in a.reasons)
    with factory() as session:
        assert list(session.scalars(select(FeatureObservation))) == []
        assert list(session.scalars(select(EligibilityAssessment))) == []


def test_saved_current_features_limit_restart_and_read_only_dependencies(setup, monkeypatch):
    scan, feature, factory, sid, bars = setup
    assert feature.compute(["ABC"])["failed"] == 0
    import traderadar.features.service as module

    monkeypatch.setattr(
        module, "compute_series", lambda *a, **k: pytest.fail("scan computed features")
    )
    first = scan.scan(limit=1, weekly_context=True)
    assert not first.errors and first.persisted == 6 and len(first.assessments) == 6
    assert all(any("WEEKLY" in w for w in a.warnings) for a in first.assessments)
    scan.clock = lambda: NOW + timedelta(minutes=1)
    scan.features.clock = scan.clock
    again = scan.scan(limit=1, weekly_context=True)
    assert again.reused == 6 and again.persisted == 0
    assert [a.observation_id for a in first.assessments] == [
        a.observation_id for a in again.assessments
    ]
    with factory() as session:
        assert len(list(session.scalars(select(StrategyObservation)))) == 6
        assert len(list(session.scalars(select(FeatureObservation)))) == 1
        assert len(list(session.scalars(select(DailyPrice)))) == len(bars)
        assert list(session.scalars(select(EligibilityAssessment))) == []


def test_correction_outdated_recompute_revert_preserves_observations(setup):
    scan, feature, factory, sid, bars = setup
    feature.compute(["ABC"])
    first = scan.scan(["ABC"])
    with factory() as session:
        upsert_bars(session, sid, [dict(bars[4], high=200)], "yfinance", NOW)
    outdated = scan.scan(["ABC"])
    assert outdated.persisted == 6 and all(
        a.state == ScanState.NOT_EVALUABLE for a in outdated.assessments
    )
    feature.compute(["ABC"])
    corrected = scan.scan(["ABC"])
    assert corrected.persisted == 6
    with factory() as session:
        upsert_bars(session, sid, [bars[4]], "yfinance", NOW)
    reverted = scan.scan(["ABC"])
    assert reverted.reused == 6
    assert [a.observation_id for a in reverted.assessments] == [
        a.observation_id for a in first.assessments
    ]
    with factory() as session:
        assert len(list(session.scalars(select(FeatureObservation)))) == 2


def test_fail_not_default_selected_and_filters_validated(setup):
    scan, feature, factory, sid, bars = setup
    with factory() as session:
        upsert_bars(
            session, sid, [dict(bars[-1], open=9, high=10, low=8, close=9)], "yfinance", NOW
        )
    assert not scan.scan().assessments
    explicit = scan.scan(["ABC"], profile="core")
    assert len(explicit.assessments) == 2 and all(
        a.state == ScanState.NOT_EVALUABLE for a in explicit.assessments
    )
    with pytest.raises(ValueError):
        scan.scan(profile="core", setups=["TACTICAL_EMA100_BOUNCE"])
    with pytest.raises(ValueError):
        scan.scan(limit=0)


def test_saved_warmup_excludes_only_unavailable_families(setup):
    scan, feature, factory, sid, bars = setup
    # A recent IPO can have valid short EMA features but no long EMA.
    with factory() as session:
        for row in list(session.scalars(select(DailyPrice)))[:-55]:
            session.delete(row)
    assert feature.compute(["ABC"])["failed"] == 0
    report = scan.scan(["ABC"])
    states = {a.setup.value: a.state for a in report.assessments}
    assert states["CORE_EMA20_PULLBACK"] != ScanState.NOT_EVALUABLE
    assert states["CORE_EMA50_PULLBACK"] != ScanState.NOT_EVALUABLE
    assert states["TACTICAL_EMA200_BOUNCE"] == ScanState.NOT_EVALUABLE


def test_per_security_write_failure_rolls_back_and_keeps_peer(setup, monkeypatch):
    scan, feature, factory, sid, bars = setup
    with factory() as session:
        apply_listings(
            session, [dict(symbol="XYZ", exchange="NASDAQ", asset_type="stock")], "test", NOW
        )
        other = session.scalar(select(Security).where(Security.symbol == "XYZ")).id
        upsert_bars(session, other, bars, "yfinance", NOW)
    feature.compute(["ABC", "XYZ"])
    from traderadar.strategies import repository

    original = repository.save

    def failing(session, **kwargs):
        result = original(session, **kwargs)
        if kwargs["security_id"] == other:
            raise RuntimeError("simulated interrupted write")
        return result

    monkeypatch.setattr(repository, "save", failing)
    report = scan.scan(["ABC", "XYZ"])
    assert report.persisted == 6 and len(report.errors) == 1
    with factory() as session:
        assert len(list(session.scalars(select(StrategyObservation)))) == 6


def test_changed_outcome_is_audited_even_with_same_dependencies(setup, monkeypatch):
    scan, feature, factory, sid, bars = setup
    feature.compute(["ABC"])
    first = scan.scan(["ABC"])
    import traderadar.strategies.service as module

    original = module.evaluate_long_call

    def changed(inputs, config):
        results = original(inputs, config)
        results[0].warnings.append("NEW_DIAGNOSTIC")
        return results

    monkeypatch.setattr(module, "evaluate_long_call", changed)
    second = scan.scan(["ABC"])
    assert second.persisted == 1 and second.reused == 5
    assert second.assessments[0].candidate_id == first.assessments[0].candidate_id
    assert second.assessments[0].observation_id != first.assessments[0].observation_id
    assert "NEW_DIAGNOSTIC" in second.assessments[0].warnings
    assert "NEW_DIAGNOSTIC" not in first.assessments[0].warnings


def test_rank_uses_confirmation_then_coverage_normalized_and_ties(setup, monkeypatch):
    scan, feature, factory, sid, bars = setup
    import traderadar.strategies.service as module
    from traderadar.strategies.contracts import CandidateAssessment, TechnicalScore

    def assessment(setup, state, coverage, normalized, earned):
        return CandidateAssessment(
            security_id=sid,
            symbol="ABC",
            profile="CORE",
            setup=setup,
            state=state,
            score_contract="TEST",
            signal_session=date(2026, 10, 9),
            score=TechnicalScore(
                components=[],
                earned_points=earned,
                available_max=75 * coverage,
                coverage=coverage,
                technical_normalized=normalized,
            ),
        )

    expected = [
        assessment("CORE_EMA20_PULLBACK", "TECHNICAL_CONFIRMATION", 0.5, 70, 25),
        assessment("CORE_EMA50_PULLBACK", "DEVELOPING", 1, 90, 50),
    ]
    monkeypatch.setattr(module, "evaluate_long_call", lambda *_: list(reversed(expected)))
    report = scan.scan(["ABC"])
    assert not report.errors
    assert (
        next(iter(report.ranked_candidates.values()))[0].state == ScanState.TECHNICAL_CONFIRMATION
    )
    # An evaluator's normalized score remains the authoritative tie-breaker after coverage.
    expected[0].state = ScanState.DEVELOPING
    expected[0].score.coverage = 1
    expected[0].score.technical_normalized = 95
    report = scan.scan(["ABC"])
    assert next(iter(report.ranked_candidates.values()))[0].setup.value == "CORE_EMA20_PULLBACK"
