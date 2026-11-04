from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from traderadar.portfolio.allocation import allocate
from traderadar.portfolio.contracts import (
    ExactContract,
    ReturnPoint,
    ReturnSample,
    SectorSnapshot,
    SelectionPolicy,
)
from traderadar.portfolio.exposure import correlation_clusters, pair_exposures
from traderadar.portfolio.selection import assess_cohort
from traderadar.portfolio.service import PortfolioService
from traderadar.research.calibration import CalibrationProtocol, assess_calibration
from traderadar.strategies.contracts import CandidateAssessment

ASOF = datetime.fromisoformat("2026-04-01T16:00:00-04:00")


def candidate(sid):
    return CandidateAssessment(
        security_id=sid,
        symbol=f"S{sid}",
        profile="CORE",
        setup="CORE_EMA20_PULLBACK",
        state="DEVELOPING",
        score_contract="80",
        signal_session=ASOF.date(),
        candidate_id=f"candidate-{sid}",
    )


def policy(**kwargs):
    return SelectionPolicy(strategy_profile="CORE", score_contract="80", **kwargs)


def sector(sid):
    return SectorSnapshot(
        id=f"sector-{sid}",
        security_id=sid,
        sector=f"sector-{sid}",
        known_at=ASOF,
        asof=ASOF,
        stale_after=ASOF + timedelta(days=10),
        source="fixture",
    )


def sample(sid, values):
    from traderadar.market.calendar import NYSECalendar

    sessions = NYSECalendar().sessions(
        ASOF.date() - timedelta(days=len(values) * 3 + 14), ASOF.date()
    )[-len(values) :]
    return ReturnSample(
        id=f"return-{sid}",
        security_id=sid,
        known_at=ASOF,
        adjustment_basis="SPLIT_ADJUSTED",
        points=tuple(ReturnPoint(session=sessions[i], value=v) for i, v in enumerate(values)),
    )


def test_pairwise_alignment_and_absolute_clusters():
    p = policy(min_pair_observations=3, correlation_window_sessions=5)
    a = sample(1, [0.1, 0.2, 0.3, 0.4, 0.5])
    b = sample(2, [-0.1, -0.2, -0.3, -0.4, -0.5])
    pairs = pair_exposures([1, 2], (a, b), (), (sector(1), sector(2)), ASOF, p)
    assert pairs[0].correlation == pytest.approx(-1)
    assert correlation_clusters([1, 2], pairs, 0.8) == {1: 1, 2: 1}
    late = b.model_copy(update={"known_at": ASOF + timedelta(seconds=1)})
    assert pair_exposures([1, 2], (a, late), (), (), ASOF, p)[0].correlation is None


def test_unknowns_not_zero_and_raw_preserved():
    cs = [candidate(2), candidate(1)]
    run = assess_cohort(cs, asof=ASOF, policy=policy())
    assert run.raw_rank_ids == ("candidate-1", "candidate-2")
    assert not run.ordered_shortlist_ids
    assert all(d.status == "UNKNOWN" for d in run.decisions)
    assert assess_cohort(cs, asof=ASOF, policy=policy()).id == run.id


def fixture_run():
    cs = [candidate(i) for i in (1, 2, 3)]
    returns = [
        sample(1, [0.1, -0.1, 0.1, -0.1, 0.1]),
        sample(2, [0.1, 0.1, -0.1, -0.1, 0.1]),
        sample(3, [0.1, -0.1, -0.1, 0.1, -0.1]),
    ]
    return assess_cohort(
        cs,
        asof=ASOF,
        policy=policy(min_pair_observations=3, correlation_window_sessions=5),
        returns=returns,
        sectors=[sector(i) for i in (1, 2, 3)],
    )


def contracts(run):
    return [
        ExactContract(
            recommendation_id=cid,
            candidate_id=cid,
            assessment_id=cid,
            security_id=int(cid[-1]),
            contract_id=cid,
            legs=({"contract_id": cid},),
            currency="USD",
            known_at=ASOF,
            eligible=True,
            entry_policy_version="NEXT_SESSION_V1",
            premium_per_unit=Decimal("90"),
            risk_per_unit=Decimal("90"),
            fees_per_unit=Decimal("1"),
            quoted_size=10,
            debit_or_credit="DEBIT",
        )
        for cid in run.ordered_shortlist_ids
    ]


def test_decimal_allocation_sector_actual_risk_and_idempotence():
    run = fixture_run()
    assert len(run.ordered_shortlist_ids) == 3
    result = allocate(run, contracts(run), budget="300", currency="USD")
    assert result.reserved == Decimal("273")
    assert result.residual_cash == Decimal("27")
    assert all(
        a.integer_quantity == 1 and a.allocation_status == "PROPOSED" for a in result.allocations
    )
    assert allocate(run, contracts(run), budget="300", currency="USD").id == result.id
    expensive = [c.model_copy(update={"risk_per_unit": Decimal("150")}) for c in contracts(run)]
    assert not allocate(run, expensive, budget="300", currency="USD").allocations
    with pytest.raises(ValueError):
        allocate(run, contracts(run), budget="NaN", currency="USD")


def test_immutable_repository_and_offline_service(tmp_path):
    service = PortfolioService(tmp_path)
    run = service.assess(dict(asof=ASOF, policy=policy(), candidates=[candidate(1)]))
    assert service.explain(run.id) == run
    first = service.allocate(run.id, "100", "USD")
    assert service.allocate(run.id, "100", "USD") == first
    with pytest.raises(ValueError, match="immutable"):
        service.allocate(run.id, "200", "USD")
    path = tmp_path / ".traderadar" / "portfolio" / "runs" / f"{run.id}.json"
    path.write_text(path.read_text().replace("INFEASIBLE", "COMPLETE"))
    with pytest.raises(ValueError, match="hash"):
        service.explain(run.id)


def test_calibration_gate_reports_actual_zero_counts():
    protocol = CalibrationProtocol(
        version="fixture",
        feature_names=("technical",),
        train_end=ASOF - timedelta(days=90),
        validation_end=ASOF - timedelta(days=30),
        test_end=ASOF,
    )
    result, splits = assess_calibration([], protocol, asof=ASOF)
    assert result["status"] == "INSUFFICIENT_EVIDENCE"
    assert result["counts"]["completed_eligible"] == 0
    assert not result["automatic_promotion"]
    assert splits == ([], [], [])


def test_chronological_calibration_fit_is_persisted_without_promotion(tmp_path):
    from traderadar.portfolio.repository import PortfolioRepository
    from traderadar.research.calibration import CalibrationObservation, persist_calibration

    protocol = CalibrationProtocol(
        version="fixture-fit",
        feature_names=("signal",),
        min_completed=100,
        min_per_class=20,
        min_effective_clusters=50,
        min_per_parameter=20,
        min_test=10,
        min_regimes=2,
        min_sectors=3,
        embargo_days=0,
        train_end=ASOF - timedelta(days=90),
        validation_end=ASOF - timedelta(days=40),
        test_end=ASOF,
    )
    rows = []
    for split, base in enumerate(
        (ASOF - timedelta(days=150), ASOF - timedelta(days=80), ASOF - timedelta(days=35))
    ):
        for i in range(40):
            stamp = base + timedelta(hours=i)
            rows.append(
                CalibrationObservation(
                    id=f"{split}-{i}",
                    security_id=split * 100 + i,
                    cluster_id=f"cluster-{split}-{i}",
                    asof=stamp,
                    feature_known_at=stamp,
                    completed_at=stamp + timedelta(days=1),
                    label_known_at=stamp + timedelta(days=1),
                    label=i % 2,
                    features={"signal": float(i % 2)},
                    regime=str(i % 2),
                    sector=str(i % 3),
                    net_pnl=1 if i % 2 else -1,
                )
            )
    repository = PortfolioRepository(tmp_path)
    result = persist_calibration(
        rows, protocol, asof=ASOF, trial_id="existing-trial", repository=repository
    )
    assert result["status"] == "EXPERIMENT_FITTED"
    assert result["counts"]["train"] == 40
    assert result["counts"]["test"] == 40
    assert len(result["coefficients"]) == 2
    assert not result["automatic_promotion"]
    assert repository.read("calibration", result["id"])["data_hash"] == result["data_hash"]
    # Repeated underlying clusters cannot contaminate later splits.
    polluted = [r.model_copy(update={"cluster_id": "same"}) for r in rows]
    gate, _ = assess_calibration(polluted, protocol, asof=ASOF)
    assert gate["status"] == "INSUFFICIENT_EVIDENCE"
    assert gate["counts"]["test"] == 0


def test_calendar_gaps_do_not_create_zero_or_multisession_daily_returns():
    from traderadar.portfolio.returns import returns_from_bars

    sessions = [date(2026, 3, 25) + timedelta(days=i) for i in range(3)]
    sample = returns_from_bars(
        security_id=1,
        prices=[(sessions[0], 100), (sessions[2], 110)],
        expected_sessions=sessions,
        known_at=ASOF,
        adjustment_basis="SPLIT_ADJUSTED",
    )
    assert sample.points == ()
    assert sample.missing_sessions == (sessions[1],)


def test_holdings_publication_and_partial_disclosure_are_causal_unknowns():
    from traderadar.portfolio.contracts import Constituent, HoldingsSnapshot

    fund = sector(2).model_copy(update={"is_fund": True})
    holding = HoldingsSnapshot(
        id="h",
        fund_security_id=2,
        effective_date=ASOF.date(),
        published_at=ASOF + timedelta(days=1),
        known_at=ASOF,
        source="fixture",
        constituents=(Constituent(security_id=1, weight=Decimal(".9")),),
        stale_after=ASOF + timedelta(days=10),
    )
    samples = (sample(1, [0.1, 0.2, 0.3]), sample(2, [0.3, 0.1, 0.2]))
    p = policy(min_pair_observations=3)
    pair = pair_exposures([1, 2], samples, (holding,), (sector(1), fund), ASOF, p)[0]
    assert pair.holdings_overlap is None
    assert pair.overlap_status == "OVERLAP_UNKNOWN"
    known = holding.model_copy(update={"published_at": ASOF})
    pair = pair_exposures([1, 2], samples, (known,), (sector(1), fund), ASOF, p)[0]
    assert pair.holdings_overlap == pytest.approx(0.9)
    assert pair.overlap_status == "PARTIAL_DISCLOSURE"
    assert pair.coverage["h"]["unreported_weight"] == "0.1"


def test_late_known_labels_cannot_enter_prior_training_fold():
    from traderadar.research.calibration import CalibrationObservation

    protocol = CalibrationProtocol(
        version="late-label",
        feature_names=("signal",),
        train_end=ASOF - timedelta(days=90),
        validation_end=ASOF - timedelta(days=30),
        test_end=ASOF,
    )
    row = CalibrationObservation(
        id="late",
        security_id=1,
        cluster_id="one",
        asof=ASOF - timedelta(days=120),
        feature_known_at=ASOF - timedelta(days=120),
        completed_at=ASOF - timedelta(days=110),
        label_known_at=ASOF - timedelta(days=10),
        label=1,
        features={"signal": 1.0},
        regime="r",
        sector="s",
        net_pnl=1.0,
    )
    gate, (train, val, test) = assess_calibration([row], protocol, asof=ASOF)
    assert gate["counts"]["completed_eligible"] == 0
    assert gate["counts"]["point_in_time_eligible_before_split"] == 1
    assert train == [] and val == [] and test == []
    with pytest.raises(ValueError, match="timezone-aware"):
        CalibrationObservation.model_validate(
            dict(row.model_dump(), feature_known_at=datetime(2026, 1, 1))
        )
    with pytest.raises(ValueError, match="timezone-aware"):
        CalibrationProtocol.model_validate(
            dict(protocol.model_dump(), train_end=datetime(2026, 1, 1))
        )


def test_calibration_gate_uses_purged_cohorts_and_independent_heldout_evidence():
    from traderadar.research.calibration import CalibrationObservation

    protocol = CalibrationProtocol(
        version="cohort-gate",
        feature_names=("signal",),
        min_completed=30,
        min_per_class=2,
        min_effective_clusters=20,
        min_per_parameter=2,
        min_regimes=2,
        min_sectors=2,
        min_test=4,
        embargo_days=0,
        train_end=ASOF - timedelta(days=90),
        validation_end=ASOF - timedelta(days=50),
        test_end=ASOF - timedelta(days=20),
    )
    rows = []
    for split, days in enumerate((120, 80, 40, 10)):
        for i in range(100 if split == 3 else 4):
            stamp = ASOF - timedelta(days=days) + timedelta(minutes=i)
            rows.append(
                CalibrationObservation(
                    id=f"{split}-{i}",
                    security_id=split * 1000 + i,
                    cluster_id="heldout-one-cluster" if split == 2 else f"{split}-{i}",
                    asof=stamp,
                    feature_known_at=stamp,
                    completed_at=stamp + timedelta(days=1),
                    label_known_at=stamp + timedelta(days=1),
                    label=i % 2,
                    features={"signal": float(i % 2)},
                    regime=f"regime-{i}" if split == 3 else "only-retained-regime",
                    sector=f"sector-{i}" if split == 3 else "only-retained-sector",
                    net_pnl=1.0,
                )
            )
    gate, _ = assess_calibration(rows, protocol, asof=ASOF)
    assert gate["status"] == "INSUFFICIENT_EVIDENCE"
    assert gate["counts"]["completed_eligible"] == 12
    assert gate["counts"]["effective_clusters"] == 9
    assert gate["counts"]["test_effective_clusters"] == 1
    assert gate["counts"]["regimes"] == gate["counts"]["sectors"] == 1
    assert gate["worst_case_probability_se"] == 0.5
    assert "COMPLETED_ELIGIBLE_BELOW_PROTOCOL_MINIMUM" in gate["reason_codes"]
    assert "CLUSTER_ADJUSTED_PRECISION_INSUFFICIENT" in gate["reason_codes"]


def test_correlation_window_is_anchored_to_completed_exchange_sessions():
    old = tuple(
        ReturnPoint(session=date(2025, 1, 2) + timedelta(days=i), value=0.01 * i)
        for i in range(100)
    )
    points = old + (ReturnPoint(session=ASOF.date(), value=0.5),)
    a = ReturnSample(
        id="a", security_id=1, known_at=ASOF, adjustment_basis="SPLIT_ADJUSTED", points=points
    )
    b = a.model_copy(update={"id": "b", "security_id": 2})
    p = policy(min_pair_observations=3, correlation_window_sessions=5)
    pair = pair_exposures([1, 2], (a, b), (), (), ASOF, p)[0]
    assert pair.pair_count == 1
    assert pair.status == "INSUFFICIENT" and pair.correlation is None
    before_open = ASOF.replace(hour=8)
    a = a.model_copy(update={"known_at": before_open})
    b = b.model_copy(update={"known_at": before_open})
    pair = pair_exposures([1, 2], (a, b), (), (), before_open, p)[0]
    assert pair.pair_count == 0


def test_service_full_cohort_revision_includes_exact_quotes_and_source_ids(tmp_path):
    from traderadar.portfolio.service import CohortInput

    run = fixture_run()
    cohort = CohortInput(
        asof=ASOF,
        policy=policy(),
        candidates=(candidate(1),),
        contracts=(contracts(run)[0],),
        source_ids=("quote-revision-1",),
    )
    service = PortfolioService(tmp_path)
    original = service.assess(cohort)
    revised = service.assess(
        cohort.model_copy(
            update={"contracts": (cohort.contracts[0].model_copy(update={"quoted_size": 1}),)}
        )
    )
    # Original fixture quoted_size is ten; revised quote gets its own immutable run.
    assert revised.id != original.id
    changed_source = service.assess(cohort.model_copy(update={"source_ids": ("quote-revision-2",)}))
    assert changed_source.id not in (original.id, revised.id)
    assert service.assess(cohort).id == original.id
    assert service.explain(original.id) == original
