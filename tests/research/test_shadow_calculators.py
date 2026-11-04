from datetime import UTC, date, datetime, timedelta

import pytest

from traderadar.features.contracts import FeatureBar
from traderadar.market.calendar import NYSECalendar
from traderadar.research.contracts import BenchmarkMapping, Reference, ShadowConfig, ready
from traderadar.research.regimes import Membership, UniverseMembership, compute_breadth
from traderadar.research.relative_strength import compute_relative_context
from traderadar.research.repository import ResearchRepository
from traderadar.research.smc_sequences import replay_sequences
from traderadar.research.trade_geometry import compute_trade_geometry

CAL = NYSECalendar()
CUTOFF = datetime(2026, 10, 15, 22, tzinfo=UTC)


def bars(count=100, start=date(2026, 1, 2)):
    sessions = CAL.sessions(start, start + timedelta(days=count * 2))[:count]
    return [
        FeatureBar(
            session_date=d, open=100 + i, high=102 + i, low=98 + i, close=101 + i, volume=1000
        )
        for i, d in enumerate(sessions)
    ]


def mapping(role="market", asset_type="STOCK", known_at=CUTOFF):
    return BenchmarkMapping(
        security_id=1,
        benchmark_id=2,
        role=role,
        asset_type=asset_type,
        version="v1",
        effective_from=date(2025, 1, 1),
        known_at=known_at,
        source="fixture",
        evidence_hash="fixture",
    )


def relative(subject, benchmark, **kwargs):
    return compute_relative_context(
        subject,
        {2: benchmark},
        [mapping()],
        CUTOFF,
        run_id="r",
        observation_id=1,
        security_id=1,
        decision_session=subject[-1].session_date,
        asset_type="STOCK",
        **kwargs,
    )


def test_exact_returns_excess_and_future_prefix():
    subject = bars()
    benchmark = [
        b.model_copy(update={"close": 100.0, "open": 100.0, "high": 101.0, "low": 99.0})
        for b in subject
    ]
    got = relative(subject, benchmark)
    for n in (5, 20, 60):
        expected = subject[-1].close / subject[-1 - n].close - 1
        assert got.metrics[f"return_{n}"].value == pytest.approx(expected)
        assert got.metrics[f"market_excess_{n}"].value == pytest.approx(expected)
    appended = bars(110)
    again = compute_relative_context(
        appended,
        {2: benchmark + appended[100:]},
        [mapping()],
        CUTOFF,
        run_id="r",
        observation_id=1,
        security_id=1,
        decision_session=subject[-1].session_date,
        asset_type="STOCK",
    )
    assert again.model_dump() == got.model_dump()
    assert got.metrics["sector_excess_20"].value is None


def test_gap_and_basis_and_unknown_etf():
    subject = bars()
    assert relative(subject, subject[:-3] + subject[-2:]).metrics["market_excess_5"].value is None
    mixed = [b.model_copy(update={"price_basis": "total_return"}) for b in subject]
    assert relative(subject, mixed).metrics["market_excess_20"].status == "INVALID_INPUT"
    got = compute_relative_context(
        subject,
        {2: subject},
        [mapping()],
        CUTOFF,
        run_id="r",
        observation_id=1,
        security_id=1,
        decision_session=subject[-1].session_date,
        asset_type="ETF",
    )
    assert got.metrics["market_excess_20"].value is None


def test_mapping_after_cutoff_and_weekly_independence():
    subject = bars()
    got = compute_relative_context(
        subject,
        {2: subject},
        [mapping(known_at=CUTOFF + timedelta(days=1))],
        CUTOFF,
        run_id="r",
        observation_id=1,
        security_id=1,
        decision_session=subject[-1].session_date,
        asset_type="STOCK",
    )
    assert got.metrics["market_excess_20"].value is None
    assert got.metrics["weekly_return_4"].value is None
    assert got.metrics["return_60"].status == "READY"


def test_breadth_denominator_and_membership_gap():
    members = tuple(
        Membership(security_id=i, effective_from=date(2020, 1, 1), known_at=CUTOFF)
        for i in (1, 2, 3)
    )
    membership = UniverseMembership(
        scope="stocks",
        version="v",
        effective_from=date(2020, 1, 1),
        known_at=CUTOFF,
        members=members,
        history_complete=True,
        source="fixture",
        evidence_hash="x",
    )
    got = compute_breadth(
        membership,
        {1: ready(0.1, end=CUTOFF.date()), 2: ready(-0.1, end=CUTOFF.date())},
        session=CUTOFF.date(),
        cutoff=CUTOFF,
    )
    assert (got.expected_count, got.valid_count, got.positive_count) == (3, 2, 1)
    assert got.breadth.value is None
    assert got.coverage == pytest.approx(2 / 3)
    gap = membership.model_copy(update={"history_complete": False})
    assert (
        "HISTORICAL_MEMBERSHIP_GAP"
        in compute_breadth(gap, {}, session=CUTOFF.date(), cutoff=CUTOFF).breadth.reasons
    )


def geometry(subject, target=None, invalidation=None, refs=(), **kwargs):
    return compute_trade_geometry(
        subject,
        {
            "touch_session": subject[15].session_date,
            "confirmation_session": subject[17].session_date,
            "confirmation_price": subject[17].close,
            "pullback_low": 110,
            "selected_ema": 120,
        },
        run_id="r",
        observation_id=1,
        security_id=1,
        decision_session=subject[-1].session_date,
        setup="CORE_EMA20_PULLBACK",
        historical_target=target,
        invalidation=invalidation,
        resistance_candidates=refs,
        **kwargs,
    )


def ref(subject, price, source_id="r", known=10):
    return Reference(
        source_id=source_id,
        source_type="pivot_high",
        price=price,
        origin_session=subject[5].session_date,
        known_at=subject[known].session_date,
    )


def test_geometry_exhaustion_never_retargets_and_positive_risk():
    subject = bars(40)
    old = ref(subject, 130)
    current = ref(subject, 150, "current", 30)
    got = geometry(subject, old, ref(subject, 110, "stop"), [current])
    assert got.historical_target == old
    assert got.historical_target_status == "EXHAUSTED"
    assert got.first_resistance == current
    assert got.metrics["opportunity_remaining_fraction"].value < 0
    assert got.metrics["reward_risk_to_first_resistance"].value == pytest.approx(10 / 30)
    invalid = geometry(subject, old, ref(subject, 140, "stop"), [current])
    assert invalid.metrics["risk_atr"].status == "INVALID_INPUT"
    assert invalid.metrics["reward_risk_to_first_resistance"].value is None


def test_geometry_target_known_at_confirmation_rejected_and_missing_atr():
    subject = bars(40)
    assert geometry(subject, ref(subject, 150, known=17)).historical_target is None
    flat = [
        b.model_copy(update={"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0})
        for b in subject
    ]
    assert geometry(flat).metrics["atr14"].value is None
    assert geometry(subject).first_resistance is None


def smc(subject, **kwargs):
    return replay_sequences(
        subject,
        run_id="r",
        observation_id=1,
        security_id=1,
        decision_session=subject[-1].session_date,
        **kwargs,
    )


def test_smc_pivot_confirmation_strict_ties_and_prefix():
    subject = bars(45)
    subject = [
        b.model_copy(update={"open": 100.0, "close": 100.0, "high": 102.0, "low": 98.0})
        for b in subject
    ]
    subject[18] = subject[18].model_copy(update={"low": 95.0})
    subject[28] = subject[28].model_copy(update={"low": 95.0})
    before = smc(subject[:23])
    assert not before.pivots
    got = smc(subject[:24])
    assert got.pivots[0].origin_session == subject[18].session_date
    assert got.pivots[0].known_at == subject[23].session_date
    full = smc(subject)
    assert len(full.pairs) == 1
    assert full.pairs[0].pair_gap_bars == 10
    assert full.pairs[0].confirmation_session == subject[33].session_date
    replay = replay_sequences(
        subject,
        run_id="r",
        observation_id=1,
        security_id=1,
        decision_session=subject[33].session_date,
    )
    assert replay == smc(subject[:34])
    assert all(p.side == "low" for p in full.pivots)  # flat highs are ties, not strict pivots


def test_smc_pair_invalidation_no_resurrection_and_gap_unknown():
    subject = bars(45)
    subject = [
        b.model_copy(update={"open": 100.0, "close": 100.0, "high": 102.0, "low": 98.0})
        for b in subject
    ]
    subject[18] = subject[18].model_copy(update={"low": 95.0})
    subject[25] = subject[25].model_copy(update={"open": 94.0, "close": 94.0, "low": 93.0})
    subject[32] = subject[32].model_copy(update={"low": 95.0})
    got = smc(subject)
    assert not any(p.pivot_ids[0] == got.pivots[0].pivot_id for p in got.pairs)
    assert smc(subject[:20] + subject[21:]).reasons == ("GAPPED_SESSIONS",)


def test_immutable_sidecars(tmp_path):
    repository = ResearchRepository(tmp_path, project_root=tmp_path)
    snapshot = geometry(bars(40))
    path = repository.write_snapshot(snapshot)
    assert repository.write_snapshot(snapshot) == path
    repository.write_manifest("one", {"a": 1})
    with pytest.raises(ValueError, match="Immutable"):
        repository.write_manifest("one", {"a": 2})


def sequence_fixture():
    subject = bars(30)
    subject = [
        b.model_copy(update={"open": 100.0, "close": 100.0, "high": 102.0, "low": 98.0})
        for b in subject
    ]
    edits = {
        16: (100, 105, 99, 102),
        17: (100, 103, 99, 101),
        18: (100, 104, 95, 100),
        19: (101, 108, 99, 106),
        20: (106, 110, 100, 107),
        21: (102, 108, 99, 103),
        22: (100, 104, 95, 100),
        23: (100, 103, 99, 100),
        24: (100, 103, 94, 100),
        25: (105, 113, 100, 112),
        26: (111, 112, 109, 111),
    }
    for i, (o, h, lo, c) in edits.items():
        subject[i] = subject[i].model_copy(update={"open": o, "high": h, "low": lo, "close": c})
    return subject


def test_strict_complete_sequence_and_intervening_invalidation():
    subject = sequence_fixture()
    config = ShadowConfig(pivot_left=1, pivot_right=1)
    got = smc(subject[:27], config=config)
    seq = next(s for s in got.sequences if s.state == "RETEST_CONFIRMED")
    ev = {e.event_id: e for e in got.events}
    pair = next(p for p in got.pairs if p.pair_id == seq.eql_id)
    assert pair.confirmation_session < ev[seq.sweep_id].event_session
    assert (
        ev[seq.sweep_id].event_session
        < ev[seq.break_id].event_session
        < ev[seq.retest_id].event_session
    )
    assert ev[seq.break_id].event_type == "BOS"
    assert seq.break_reference.price == 110
    assert seq.break_reference.known_at < ev[seq.sweep_id].event_session
    # Break bar intersects its zone but cannot be its own retest.
    at_break = smc(subject[:26], config=config)
    assert not any(s.state == "RETEST_CONFIRMED" for s in at_break.sequences)
    subject[26] = subject[26].model_copy(update={"open": 100, "high": 112, "low": 93, "close": 94})
    failed = smc(subject[:27], config=config)
    same = next(s for s in failed.sequences if s.sequence_id == seq.sequence_id)
    assert same.state == "INVALIDATED"
    assert same.retest_id is None


def test_independent_weekly_excludes_partial_current_week():
    daily = bars(100)
    end = date(2026, 4, 8)  # Wednesday
    weekly_dates = []
    start = date(2025, 12, 1)
    while start <= end:
        days = CAL.sessions(start, start + timedelta(days=6))
        if days:
            weekly_dates.append(days[-1])
        start += timedelta(days=7)
    weekly = [
        FeatureBar(
            session_date=d,
            timeframe="1w",
            open=100 + i,
            high=102 + i,
            low=98 + i,
            close=101 + i,
            volume=1000,
        )
        for i, d in enumerate(weekly_dates)
    ]
    subject = [b for b in daily if b.session_date <= end]
    got = compute_relative_context(
        subject,
        {2: subject},
        [mapping()],
        CUTOFF,
        run_id="r",
        observation_id=1,
        security_id=1,
        decision_session=end,
        asset_type="STOCK",
        subject_weekly=weekly,
        benchmark_weekly={2: weekly},
    )
    assert got.week_end == date(2026, 4, 2)  # Good Friday exchange holiday
    assert got.metrics["weekly_return_12"].status == "READY"
    assert got.metrics["weekly_market_excess_12"].value == pytest.approx(0)
    assert got.metrics["weekly_return_4"].end < end


def test_real_strategy_observation_payload_adapter(tmp_path):
    from traderadar.db.models import StrategyObservation
    from traderadar.research.service import ResearchService, observation_payload

    subject = bars(40)
    assessment = {
        "security_id": 1,
        "setup": "CORE_EMA20_PULLBACK",
        "signal_session": subject[-1].session_date.isoformat(),
        "target_ema": 120,
        "observation_id": None,
        "evidence": {
            "entry_timing": {
                "touch_session": subject[15].session_date.isoformat(),
                "confirmation_session": subject[17].session_date.isoformat(),
                "confirmation_price": subject[17].close,
                "invalidation_price": 110,
            }
        },
    }
    row = StrategyObservation(
        id=17,
        signal_session=subject[-1].session_date,
        payload={
            "assessment": assessment,
            "inputs": {"security_id": 1},
            "daily_snapshot": {},
            "weekly_snapshot": {},
            "strategy_config": {},
        },
        reconstructed=True,
    )
    assert observation_payload(row)["observation_id"] == 17
    before = row.payload.copy()
    snapshot = ResearchService(tmp_path, project_root=tmp_path).geometry("fixture", row, subject)
    assert snapshot.observation_id == 17
    assert snapshot.touch_session == subject[15].session_date
    assert snapshot.confirmation_session == subject[17].session_date
    assert snapshot.metrics["confirmation_price"].value == subject[17].close
    assert row.payload == before


def test_actual_observed_cutoff_filters_late_retrieval():
    subject = bars(40)
    actual = [b.model_copy(update={"fetched_at": CUTOFF}) for b in subject]
    got = compute_relative_context(
        actual,
        {2: actual},
        [mapping()],
        CUTOFF,
        run_id="actual",
        observation_id=1,
        security_id=1,
        decision_session=actual[-1].session_date,
        asset_type="STOCK",
        reconstructed=False,
    )
    assert got.metrics["market_excess_20"].status == "READY"
    actual[-1] = actual[-1].model_copy(update={"fetched_at": CUTOFF + timedelta(seconds=1)})
    late = compute_relative_context(
        actual,
        {2: actual},
        [mapping()],
        CUTOFF,
        run_id="actual",
        observation_id=1,
        security_id=1,
        decision_session=actual[-1].session_date,
        asset_type="STOCK",
        reconstructed=False,
    )
    assert late.metrics["return_20"].value is None


@pytest.mark.parametrize("gap,expected", [(60, 1), (61, 0)])
def test_smc_pair_gap_inclusive_boundary(gap, expected):
    subject = bars(90)
    subject = [
        b.model_copy(update={"open": 100.0, "close": 100.0, "high": 102.0, "low": 98.0})
        for b in subject
    ]
    for i in (18, 18 + gap):
        subject[i] = subject[i].model_copy(update={"low": 95.0})
    got = smc(subject[: 20 + gap], config=ShadowConfig(pivot_left=1, pivot_right=1))
    assert len(got.pairs) == expected


def test_prior_month_and_week_provenance_is_calendar_period_not_rolling():
    from traderadar.research.service import geometry_references

    subject = bars(120, date(2026, 1, 2))
    decision = date(2026, 3, 9)
    subject = [b for b in subject if b.session_date <= decision]
    _, _, references, complete = geometry_references(
        subject, {}, config=ShadowConfig(), calendar=CAL
    )
    assert complete
    pmh = next(r for r in references if r.source_type == "pmh")
    pwh = next(r for r in references if r.source_type == "pwh")
    assert pmh.provenance["period_start"] == "2026-02-01"
    assert pmh.provenance["period_end"] == "2026-02-28"
    assert pwh.provenance["period_start"] == "2026-03-02"
    assert pwh.provenance["period_end"] == "2026-03-08"
    assert pwh.known_at == decision
