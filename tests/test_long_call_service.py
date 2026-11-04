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


def test_recent_ipo_missing_full_window_is_not_evaluable(setup):
    scan, feature, factory, sid, bars = setup
    # Short EMA features do not establish complete 52-week eligibility.
    with factory() as session:
        for row in list(session.scalars(select(DailyPrice)))[:-55]:
            session.delete(row)
    assert feature.compute(["ABC"])["failed"] == 0
    report = scan.scan(["ABC"])
    states = {a.setup.value: a.state for a in report.assessments}
    assert states["CORE_EMA20_PULLBACK"] == ScanState.NOT_EVALUABLE
    assert states["CORE_EMA50_PULLBACK"] == ScanState.NOT_EVALUABLE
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
    expected[0].phase = "RECOVERED_EXTENDED"
    expected[0].state = ScanState.TECHNICAL_CONFIRMATION
    expected[1].phase = "EARLY_REVERSAL"
    report = scan.scan(["ABC"])
    assert next(iter(report.ranked_candidates.values()))[0].phase == "EARLY_REVERSAL"


def test_previous_feature_version_requires_current_recompute(setup):
    scan, feature, factory, sid, bars = setup
    from traderadar.features.contracts import FeatureConfig

    previous = FeatureService(
        factory,
        scan.calendar,
        config=FeatureConfig(calculation_version="TECHNICAL_V1.2.0"),
        clock=lambda: NOW,
    )
    assert previous.compute(["ABC"])["failed"] == 0
    outdated = scan.scan(["ABC"])
    assert not outdated.errors
    assert all(a.state == ScanState.NOT_EVALUABLE for a in outdated.assessments)
    assert all(any("OUTDATED_FEATURES" in r for r in a.reasons) for a in outdated.assessments)
    assert feature.compute(["ABC"])["failed"] == 0
    current = scan.scan(["ABC"])
    assert not current.errors
    assert all(not any("OUTDATED_FEATURES" in r for r in a.reasons) for a in current.assessments)
    with factory() as session:
        assert len(list(session.scalars(select(FeatureObservation)))) == 2


def test_v2_namespace_changes_with_config_and_preserves_v1_payload(setup):
    scan, feature, factory, sid, bars = setup
    from copy import deepcopy

    from traderadar.strategies import repository

    legacy_payload = {
        "assessment": {"score_contract": "CORE_LONG_CALL_V1", "score": {"configured_max": 75}},
        "strategy_config": {"strategy_version": "LONG_CALL_V1"},
    }
    with factory() as session:
        old, added = repository.save(
            session,
            security_id=sid,
            profile="CORE",
            setup="CORE_EMA20_PULLBACK",
            strategy_version="LONG_CALL_V1",
            config_fingerprint="legacy-v1",
            signal_session=date(2026, 10, 9),
            input_fingerprint="legacy-dependency",
            observed_at=NOW,
            state="DEVELOPING",
            payload=deepcopy(legacy_payload),
        )
        assert added
        old_id, old_candidate = old.id, old.candidate_id
    feature.compute(["ABC"])
    first = scan.scan(["ABC"])
    assert first.strategy_version == "LONG_CALL_TIMING_V3"
    assert all(a.candidate_id != old_candidate for a in first.assessments)
    scan.config = scan.config.model_copy(update={"invalidation_atr_buffer": 0.75})
    changed = scan.scan(["ABC"])
    assert changed.persisted == 6 and not changed.errors
    assert all(
        a.candidate_id != b.candidate_id for a, b in zip(first.assessments, changed.assessments)
    )
    with factory() as session:
        assert session.get(StrategyObservation, old_id).payload == legacy_payload
        before = {
            row.id: deepcopy(row.payload) for row in session.scalars(select(StrategyObservation))
        }
        upsert_bars(session, sid, [dict(bars[4], high=200)], "yfinance", NOW)
    feature.compute(["ABC"])
    assert scan.scan(["ABC"]).persisted == 6
    with factory() as session:
        assert all(
            session.get(StrategyObservation, oid).payload == value for oid, value in before.items()
        )


def test_v2_phase_and_score_roundtrip_and_outcome_identity(setup, monkeypatch):
    scan, feature, factory, sid, bars = setup
    import traderadar.strategies.service as module
    from traderadar.strategies.contracts import CandidateAssessment, TechnicalScore

    item = CandidateAssessment(
        security_id=sid,
        symbol="ABC",
        profile="CORE",
        setup="CORE_EMA20_PULLBACK",
        state="DEVELOPING",
        score_contract="CORE_LONG_CALL_TIMING_V2",
        signal_session=date(2026, 10, 9),
        phase="EARLY_REVERSAL",
        score=TechnicalScore(
            components=[], earned_points=48, available_max=80, coverage=1, technical_normalized=60
        ),
        evidence={"entry_timing": {"phase": "EARLY_REVERSAL", "entry_fresh": True}},
    )
    monkeypatch.setattr(module, "evaluate_long_call", lambda *_: [item.model_copy(deep=True)])
    first = scan.scan(["ABC"])
    again = scan.scan(["ABC"])
    assert first.persisted == 1 and again.reused == 1
    frozen = again.assessments[0]
    assert frozen.phase == "EARLY_REVERSAL"
    assert frozen.score.configured_max == 80 and frozen.score.deferred_max == 20
    assert frozen.evidence["entry_timing"]["entry_fresh"] is True
    with factory() as session:
        row = session.get(StrategyObservation, frozen.observation_id)
        assert row.payload["assessment"]["phase"] == "EARLY_REVERSAL"
    item.phase = "RECOVERED_EXTENDED"
    changed = scan.scan(["ABC"])
    assert changed.persisted == 1
    assert changed.assessments[0].candidate_id == frozen.candidate_id
    assert changed.assessments[0].observation_id != frozen.observation_id
    assert frozen.phase == "EARLY_REVERSAL"


def test_drawdown_fail_audited_and_excluded_without_deleting_prices(setup):
    scan, feature, factory, sid, bars = setup
    # A historical high in the 52-week window, outside bounded detector history.
    with factory() as session:
        upsert_bars(session, sid, [dict(bars[-100], high=300)], "yfinance", NOW)
    feature.compute(["ABC"])
    report = scan.scan(["ABC"])
    assert not report.errors
    assert all(a.state == ScanState.NO_SETUP for a in report.assessments)
    assert report.ranked_candidates == {}
    with factory() as session:
        rows = list(session.scalars(select(StrategyObservation)))
        assert len(rows) == 6
        assert len(list(session.scalars(select(DailyPrice)))) == len(bars)
        for row in rows:
            gate = row.payload["inputs"]["eligibility_evidence"]["drawdown_52w"]
            assert gate["status"] == "FAIL" and gate["high"] == 300
            assert row.payload["assessment"]["evidence"]["drawdown_52w"] == gate
