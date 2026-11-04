from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from traderadar.db.models import Base, Security
from traderadar.market.calendar import NYSECalendar
from traderadar.outcomes.contracts import Bar, EntryPlan, OutcomePolicy
from traderadar.outcomes.engine import evaluate_barriers, evaluate_horizons
from traderadar.outcomes.models import OutcomeObservation
from traderadar.outcomes.repository import resolve_episode, save_label
from traderadar.strategies.repository import save
from traderadar.validation.contracts import Fold
from traderadar.validation.service import register, run
from traderadar.validation.splits import Interval, chronological_split, fit_normalization, normalize


def fixture():
    dates = tuple(NYSECalendar().sessions(date(2025, 6, 30), date(2025, 8, 15))[:20])
    return EntryPlan(dates[0], dates, 100, 90, 110), [
        Bar(d, 100, 105, 95, 101 + i) for i, d in enumerate(dates)
    ]


def test_horizon_count_and_missing_do_not_skip():
    entry, bars = fixture()
    # Keep OHLC valid while close grows.
    bars = [replace(b, high=max(b.high, b.close)) for b in bars]
    labels = evaluate_horizons(entry, bars, (5, 10, 20), OutcomePolicy(slippage_bps=0))
    assert labels[0].end_session == date(2025, 7, 7)  # July 4 holiday excluded
    assert labels[0].metrics["gross_return"] == pytest.approx(0.05)
    assert labels[0].metrics["mae"] == pytest.approx(-0.05)
    pending = evaluate_horizons(entry, bars[:5], (5, 10), OutcomePolicy())
    assert [r.state for r in pending] == ["COMPLETE", "PENDING"]
    missing = evaluate_horizons(entry, bars[:2] + bars[3:], (5,), OutcomePolicy())
    assert missing[0].state == "PENDING"
    assert (
        evaluate_horizons(
            replace(entry, missing_resolved=True), bars[:2] + bars[3:], (5,), OutcomePolicy()
        )[0].state
        == "MISSING_DATA"
    )


def test_barriers_gap_ambiguity_costs_and_continuing_opportunity():
    entry, bars = fixture()
    policy = OutcomePolicy(slippage_bps=10, fee_bps=5)
    ambiguous = evaluate_barriers(entry, [replace(bars[0], high=111, low=89)], policy)
    assert ambiguous.state == "AMBIGUOUS"
    assert ambiguous.metrics["pessimistic"]["net_return"] < -0.1
    assert evaluate_barriers(replace(entry, price=115), bars, policy).state == (
        "NO_ENTRY_GAP_INVALIDATED"
    )
    result = evaluate_barriers(entry, [bars[0], replace(bars[1], open=85, low=80)], policy)
    assert result.metrics["exit_price"] == 85
    assert result.metrics["exit_reason"] == "STOP_GAP"
    assert evaluate_barriers(replace(entry, target=None), bars, policy).state == "NOT_EVALUABLE"
    assert evaluate_horizons(entry, bars[:5], (5,), policy)[0].state == "COMPLETE"


def test_train_normalization_and_overlap_embargo():
    dates = NYSECalendar().sessions(date(2025, 1, 2), date(2025, 5, 1))
    fold = Fold(train_start=dates[0], train_end=dates[40], test_start=dates[41], test_end=dates[50])
    rows = [
        Interval(1, dates[0], dates[10]),
        Interval(2, dates[20], dates[42]),
        Interval(3, dates[25], dates[30]),
        Interval(4, dates[42], dates[61]),
    ]
    assert chronological_split(rows, fold, dates) == ([1], [4])
    fitted = fit_normalization([1, 3])
    assert normalize([100], fitted) == [98]
    with pytest.raises(ValueError):
        chronological_split(rows, fold, dates, 19)


def test_append_only_correction_reversion_and_registered_trial():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    now = datetime(2025, 7, 1, 20, tzinfo=UTC)
    with Session(engine) as session:
        security = Security(symbol="TEST")
        session.add(security)
        session.flush()
        observation, _ = save(
            session,
            security_id=security.id,
            profile="CORE",
            setup="CORE_EMA20_PULLBACK",
            strategy_version="v3",
            config_fingerprint="x",
            signal_session=date(2025, 6, 30),
            input_fingerprint="a",
            observed_at=now,
            state="TECHNICAL_CONFIRMATION",
            payload={},
        )
        episode = resolve_episode(session, observation, NYSECalendar().sessions, now)
        entry, bars = fixture()
        label = evaluate_horizons(entry, bars[:5], (5,), OutcomePolicy())[0]
        first, added = save_label(
            session, episode, observation.id, label, OutcomePolicy(), {"bars": "a"}, now
        )
        assert added
        corrected, _ = save_label(
            session, episode, observation.id, label, OutcomePolicy(), {"bars": "b"}, now
        )
        assert corrected.supersedes_id == first.id
        reverted, added = save_label(
            session,
            episode,
            observation.id,
            label,
            OutcomePolicy(),
            {"bars": "a"},
            now + timedelta(days=1),
        )
        assert reverted.id == first.id and not added
        assert len(list(session.scalars(select(OutcomeObservation)))) == 2
        with pytest.raises(ValueError, match="preregistration"):
            run(session, "unknown")
        spec = dict(
            hypothesis="fixture",
            dataset_manifest={"coverage": "reconstructed_current_universe"},
            policy_hash=OutcomePolicy().fingerprint,
            strategy_versions=["v3"],
            folds=[
                dict(
                    train_start="2024-01-02",
                    train_end="2024-06-01",
                    test_start="2024-07-01",
                    test_end="2024-08-01",
                )
            ],
            holdout_start="2025-01-01",
            holdout_end="2025-08-01",
            outcome_ids=[first.id],
        )
        trial = register(session, spec, now=now + timedelta(days=1))
        result = run(session, trial.trial_id, now=now + timedelta(days=2))
        assert not result["gates_passed"]
        assert run(session, trial.trial_id) == result


def test_cluster_bootstrap_is_seeded_and_never_row_iid():
    from traderadar.validation.metrics import Evidence, summarize

    rows = [
        Evidence(security, date(2025, 1, 2) + timedelta(days=block * 30), value)
        for security, value in ((1, 0.02), (2, 0.04), (3, 0.06))
        for block in range(4)
    ]
    result = summarize(rows, seed=19, replicates=100)
    assert result == summarize(rows, seed=19, replicates=100)
    assert result["mean"] == pytest.approx(0.04)
    assert result["lower_95"] > 0
    assert result["effective_cluster_count"] == 3
    one = summarize([Evidence(1, date(2025, 1, 2), 0.9)] * 20, replicates=100)
    assert one["lower_95"] is None
    assert one["state"] == "INSUFFICIENT_EVIDENCE"


def test_collection_late_receipt_and_benchmark_are_dependency_addressed():
    from traderadar.db.models import DailyPrice
    from traderadar.outcomes.service import collect

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    calendar = NYSECalendar()
    now = datetime(2025, 8, 15, 22, tzinfo=UTC)
    with Session(engine) as session:
        security, spy = Security(symbol="TEST"), Security(symbol="SPY")
        session.add_all([security, spy])
        session.flush()
        observation, _ = save(
            session,
            security_id=security.id,
            profile="CORE",
            setup="CORE_EMA20_PULLBACK",
            strategy_version="v3",
            config_fingerprint="x",
            signal_session=date(2025, 6, 30),
            input_fingerprint="a",
            observed_at=datetime(2025, 7, 1, 15, tzinfo=UTC),
            state="TECHNICAL_CONFIRMATION",
            payload={"assessment": {}, "inputs": {"eligibility_evidence": {"eligible": True}}},
        )
        for sid in (security.id, spy.id):
            for day in calendar.sessions(date(2025, 7, 1), date(2025, 8, 15)):
                session.add(
                    DailyPrice(
                        security_id=sid,
                        date=day,
                        provider="fixture",
                        open=100,
                        high=111,
                        low=99,
                        close=110 if sid == security.id else 101,
                        volume=100,
                        adjusted_close=None,
                        dividends=0,
                        splits=0,
                        fetched_at=now.isoformat(),
                    )
                )
        session.flush()
        result = collect(session, date(2025, 8, 15), now=now)
        assert result["persisted"] == 4
        row = session.get(OutcomeObservation, result["selected_outcome_ids"][2])
        assert row.entry_session == date(2025, 7, 2)  # receipt after July 1 opening
        assert row.strategy_observation_id == observation.id
        assert row.payload_json["metrics"]["net_benchmark_relative_return"] > 0.08
        assert row.payload_json["manifest"]["historical_live"] is False
        repeated = collect(session, date(2025, 8, 15), now=now + timedelta(days=1))
        assert repeated["persisted"] == 0 and repeated["reused"] == 4


def test_trial_metrics_exclude_training_boundary_and_unregistered_future_comparisons():
    from traderadar.outcomes.contracts import Label

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    computed = datetime(2025, 11, 1, 20, tzinfo=UTC)
    registration_time = datetime(2025, 11, 12, 20, tzinfo=UTC)
    with Session(engine) as session:

        def outcome(entry, end, value, *, computed_at=computed, source_time=None):
            security = Security(symbol=f"T{value}")
            session.add(security)
            session.flush()
            observation, _ = save(
                session,
                security_id=security.id,
                profile="CORE",
                setup="CORE_EMA20_PULLBACK",
                strategy_version="v3",
                config_fingerprint="x",
                signal_session=entry,
                input_fingerprint="a",
                observed_at=datetime(2025, 1, 2, 20, tzinfo=UTC),
                state="TECHNICAL_CONFIRMATION",
                payload={},
            )
            episode = resolve_episode(session, observation, NYSECalendar().sessions, computed)
            manifest = {"availability": source_time.isoformat()} if source_time else {}
            row, _ = save_label(
                session,
                episode,
                observation.id,
                Label("20", "COMPLETE", entry, end, {"net_benchmark_relative_return": value}),
                OutcomePolicy(),
                manifest,
                computed_at,
            )
            return row.id

        training = outcome(date(2025, 1, 3), date(2025, 2, 3), 0.9)
        development = outcome(date(2025, 5, 1), date(2025, 5, 29), 0.1)
        outside = outcome(date(2025, 7, 1), date(2025, 7, 29), 0.8)
        crossing = outcome(date(2025, 6, 25), date(2025, 7, 24), 0.7)
        holdout = outcome(date(2025, 9, 2), date(2025, 9, 30), 0.2)
        baseline = outcome(date(2025, 5, 1), date(2025, 5, 29), 0.05)
        future = outcome(
            date(2025, 5, 1),
            date(2025, 5, 29),
            0.4,
            computed_at=registration_time + timedelta(days=1),
        )
        future_source = outcome(
            date(2025, 5, 1),
            date(2025, 5, 29),
            0.3,
            source_time=registration_time + timedelta(days=1),
        )
        spec = dict(
            hypothesis="partition regression",
            dataset_manifest={"coverage": "reconstructed_current_universe"},
            policy_hash=OutcomePolicy().fingerprint,
            strategy_versions=["v3"],
            folds=[
                dict(
                    train_start="2025-01-02",
                    train_end="2025-04-30",
                    test_start="2025-05-01",
                    test_end="2025-06-30",
                )
            ],
            holdout_start="2025-09-01",
            holdout_end="2025-10-31",
            outcome_ids=[training, development, outside, crossing, holdout],
            comparison_groups={"baseline": [baseline, future, future_source, 999999]},
            bootstrap_replicates=100,
        )
        trial = register(session, spec, now=registration_time)
        result = run(session, trial.trial_id, now=registration_time + timedelta(days=1))
        assert result["primary_outcome_ids"] == [development]
        assert result["primary_metrics"]["mean"] == pytest.approx(0.1)
        assert result["holdout_ids"] == [holdout]
        assert result["holdout_metrics"]["mean"] == pytest.approx(0.2)
        assert set(result["partition_excluded_ids"]) == {training, outside, crossing}
        comparison = result["comparisons"]["baseline"]
        assert comparison["complete_count"] == 1
        assert comparison["comparison"]["mean"] == pytest.approx(0.05)
        assert {e["reason"] for e in comparison["exclusions"]} == {
            "outcome_not_frozen_in_registered_manifest",
            "source_not_available_at_registration",
            "missing_outcome",
        }


def test_later_split_preserves_closed_horizon_and_policy_dependency():
    from traderadar.db.models import DailyPrice
    from traderadar.outcomes.service import collect

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    calendar = NYSECalendar()
    now = datetime(2025, 8, 15, 22, tzinfo=UTC)
    with Session(engine) as session:
        security = Security(symbol="SPLIT")
        session.add(security)
        session.flush()
        save(
            session,
            security_id=security.id,
            profile="CORE",
            setup="CORE_EMA20_PULLBACK",
            strategy_version="v3",
            config_fingerprint="x",
            signal_session=date(2025, 6, 30),
            input_fingerprint="a",
            observed_at=datetime(2025, 6, 30, 22, tzinfo=UTC),
            state="TECHNICAL_CONFIRMATION",
            payload={
                "assessment": {
                    "thesis": {"invalidation_price": 90, "selected_target": {"price": 110}}
                },
                "inputs": {"eligibility_evidence": {"eligible": True}},
            },
        )
        dates = calendar.sessions(date(2025, 7, 1), date(2025, 8, 15))
        for i, day in enumerate(dates):
            session.add(
                DailyPrice(
                    security_id=security.id,
                    date=day,
                    provider="fixture",
                    open=100,
                    high=111,
                    low=99,
                    close=105,
                    volume=100,
                    adjusted_close=None,
                    dividends=0,
                    splits=2 if i == 7 else 0,
                    fetched_at=now.isoformat(),
                )
            )
        session.flush()
        early = collect(session, dates[4], now=now)
        early_rows = [session.get(OutcomeObservation, i) for i in early["selected_outcome_ids"]]
        five_id = next(r.id for r in early_rows if r.horizon == "5")
        policy_id = next(r.id for r in early_rows if r.horizon == "POLICY")
        late = collect(session, dates[-1], now=now)
        late_rows = [session.get(OutcomeObservation, i) for i in late["selected_outcome_ids"]]
        assert next(r for r in late_rows if r.horizon == "5").id == five_id
        assert next(r for r in late_rows if r.horizon == "POLICY").id == policy_id
        assert next(r for r in late_rows if r.horizon == "10").state == "NOT_EVALUABLE"
        assert next(r for r in late_rows if r.horizon == "20").state == "NOT_EVALUABLE"
