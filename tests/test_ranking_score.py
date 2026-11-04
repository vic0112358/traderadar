import pytest

from traderadar.strategies.contracts import ScoreComponent, TechnicalScore
from traderadar.strategies.scoring import ranking_score


def score(quality, freshness):
    return TechnicalScore(
        components=[
            ScoreComponent(name="quality", maximum=60, earned_points=quality, available=True),
            ScoreComponent(
                name="freshness_first_confirmation_age",
                maximum=10,
                earned_points=freshness / 2,
                available=True,
            ),
            ScoreComponent(
                name="freshness_extension", maximum=10, earned_points=freshness / 2, available=True
            ),
        ],
        earned_points=quality + freshness,
        available_max=80,
        coverage=1,
        technical_normalized=100 * (quality + freshness) / 80,
    )


def test_fresher_setup_wins_when_original_totals_tie():
    late = score(46, 8)
    fresh = score(36, 18)
    assert late.earned_points == fresh.earned_points == 54
    assert ranking_score(late) == pytest.approx(49.0666667)
    assert ranking_score(fresh) == pytest.approx(56.4)
    assert late.earned_points == 54  # Original audit score stays intact.


def test_multiplier_endpoints_and_zero_quality():
    assert ranking_score(score(60, 20)) == 100
    assert ranking_score(score(60, 0)) == 40
    assert ranking_score(score(0, 20)) == 0


def test_missing_evidence_does_not_get_renormalized():
    partial = score(36, 18)
    partial.components[0].available = False
    partial.components[0].earned_points = None
    assert ranking_score(partial) is None
    assert ranking_score(None) is None


def test_inconsistent_budget_is_not_ranked_as_complete():
    invalid = score(36, 18)
    invalid.components[0].maximum = 50
    assert ranking_score(invalid) is None


def test_rank_key_uses_multiplier_after_phase_and_coverage():
    from datetime import date

    from traderadar.strategies.contracts import CandidateAssessment
    from traderadar.strategies.scoring import rank_key

    common = dict(
        security_id=1,
        profile="CORE",
        setup="CORE_EMA20_PULLBACK",
        state="TECHNICAL_CONFIRMATION",
        score_contract="TEST",
        signal_session=date(2026, 10, 15),
        phase="EARLY_REVERSAL",
    )
    late = CandidateAssessment(symbol="AAA", score=score(46, 8), **common)
    fresh = CandidateAssessment(symbol="ZZZ", score=score(36, 18), **common)
    assert sorted([late, fresh], key=rank_key)[0] is fresh
    fresh.phase = "RECOVERED_EXTENDED"
    assert sorted([late, fresh], key=rank_key)[0] is late
