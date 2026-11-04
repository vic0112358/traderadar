"""Episode denominators and non-portfolio return summaries."""

from collections import Counter
from datetime import date
from statistics import mean, median
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.db.models import StrategyCandidate, StrategyObservation
from traderadar.outcomes.models import OutcomeObservation
from traderadar.validation.metrics import Evidence, summarize


def report(
    session: Session,
    strategy_version: str,
    start: date,
    end: date,
    *,
    outcome_ids: list[int] | None = None,
) -> dict[str, Any]:
    observations = list(
        session.scalars(
            select(StrategyObservation)
            .join(
                StrategyCandidate,
                StrategyObservation.candidate_id == StrategyCandidate.candidate_id,
            )
            .where(
                StrategyCandidate.strategy_version == strategy_version,
                StrategyObservation.signal_session >= start,
                StrategyObservation.signal_session <= end,
            )
        )
    )
    original_decisions: dict[tuple[str, date], StrategyObservation] = {}
    for observation in sorted(observations, key=lambda r: (r.observed_at, r.id)):
        original_decisions.setdefault(
            (observation.candidate_id, observation.signal_session), observation
        )
    population = list(original_decisions.values())
    state_counts = Counter(o.state for o in population)
    eligible = sum(
        o.payload.get("inputs", {}).get("eligibility_evidence", {}).get("eligible") is True
        for o in population
    )
    query = (
        select(OutcomeObservation, StrategyCandidate)
        .join(
            StrategyObservation,
            OutcomeObservation.strategy_observation_id == StrategyObservation.id,
        )
        .join(StrategyCandidate, StrategyObservation.candidate_id == StrategyCandidate.candidate_id)
        .where(
            StrategyCandidate.strategy_version == strategy_version,
            StrategyObservation.signal_session >= start,
            StrategyObservation.signal_session <= end,
        )
    )
    if outcome_ids is not None:
        query = query.where(OutcomeObservation.id.in_(outcome_ids))
    rows = list(session.execute(query))
    # Without a selected dependency manifest no revision can be called current.
    cohorts: dict[str, list[float]] = {}
    for row, _ in rows:
        if row.state == "COMPLETE":
            cohorts.setdefault(row.horizon, []).append(row.payload_json["metrics"]["net_return"])
    relative = [
        Evidence(
            candidate.security_id,
            row.entry_session,
            row.payload_json["metrics"]["net_benchmark_relative_return"],
        )
        for row, candidate in rows
        if row.horizon == "20"
        and row.state == "COMPLETE"
        and "net_benchmark_relative_return" in row.payload_json["metrics"]
    ]
    return {
        "strategy_version": strategy_version,
        "benchmark_relative": summarize(relative) if outcome_ids is not None else {},
        "population": {
            "total": len(population),
            "eligible": eligible,
            "eligibility_unknown": sum(
                "eligible" not in o.payload.get("inputs", {}).get("eligibility_evidence", {})
                for o in population
            ),
            "evaluated": sum(o.state != "NOT_EVALUABLE" for o in population),
            "failed": state_counts.get("NO_SETUP", 0),
            "confirmed": state_counts.get("TECHNICAL_CONFIRMATION", 0),
            "pending": state_counts.get("DEVELOPING", 0),
            "excluded": state_counts.get("NOT_EVALUABLE", 0),
        },
        "policy_hashes": sorted({r.policy_hash for r, _ in rows}),
        "cost_conventions": [r.payload_json["manifest"].get("policy") for r, _ in rows],
        "coverage_versions": sorted(
            {r.payload_json["manifest"].get("coverage", "unknown") for r, _ in rows}
        ),
        "selection": "explicit_dependency_ids" if outcome_ids is not None else "all_revisions",
        "current_results_resolved": outcome_ids is not None,
        "episodes": len({r.episode_id for r, _ in rows}),
        "unique_securities": len({c.security_id for _, c in rows}),
        "entry_dates": len({r.entry_session for r, _ in rows}),
        "states": dict(Counter(r.state for r, _ in rows)),
        "metrics": {
            h: {
                "count": len(v),
                "net_mean": mean(v),
                "net_median": median(v),
                "win_rate": sum(x > 0 for x in v) / len(v),
            }
            for h, v in cohorts.items()
        }
        if outcome_ids is not None
        else {},
        "ambiguities": [r.payload_json["metrics"] for r, _ in rows if r.state == "AMBIGUOUS"],
        "limitations": [
            "equity price returns exclude dividends; not option outcomes",
            "no portfolio aggregation; benchmark unavailable",
            "all-revision reports suppress point estimates",
        ],
    }
