"""Append-only preregistration and conservative offline trial evaluation."""

from datetime import datetime
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.db.models import StrategyCandidate, StrategyObservation, serialize_timestamp
from traderadar.market.calendar import NYSECalendar
from traderadar.outcomes.models import OutcomeObservation
from traderadar.strategies.repository import fingerprint
from traderadar.validation.contracts import TrialSpec
from traderadar.validation.metrics import Evidence, summarize
from traderadar.validation.models import ValidationTrial
from traderadar.validation.splits import Interval, chronological_split


def register(
    session: Session,
    spec: dict[str, Any],
    *,
    now: datetime | None = None,
    parent_registration_event_id: int | None = None,
) -> ValidationTrial:
    frozen = TrialSpec.model_validate(spec).model_dump(mode="json")
    if parent_registration_event_id is not None:
        parent = session.get(ValidationTrial, parent_registration_event_id)
        if parent is None or parent.phase != "REGISTERED":
            raise ValueError("Parent must identify a REGISTERED event")
    now = now or datetime.now(ZoneInfo("America/New_York"))
    row = ValidationTrial(
        trial_id=str(uuid4()),
        registered_at=serialize_timestamp(now),
        parent_registration_event_id=parent_registration_event_id,
        phase="REGISTERED",
        spec_hash=fingerprint(frozen),
        event_hash=fingerprint({"phase": "REGISTERED", "spec": frozen}),
        payload_json=frozen,
    )
    session.add(row)
    session.flush()
    return row


def run(
    session: Session, trial_id: str, *, calendar: Any = None, now: datetime | None = None
) -> dict[str, Any]:
    registration = session.scalar(
        select(ValidationTrial).where(
            ValidationTrial.trial_id == trial_id, ValidationTrial.phase == "REGISTERED"
        )
    )
    if registration is None:
        raise ValueError("Evaluation requires preregistration; holdout access refused")
    terminal = session.scalar(
        select(ValidationTrial).where(
            ValidationTrial.trial_id == trial_id, ValidationTrial.phase != "REGISTERED"
        )
    )
    if terminal:
        return terminal.payload_json
    spec = TrialSpec.model_validate(registration.payload_json)
    if fingerprint(registration.payload_json) != registration.spec_hash:
        raise ValueError("Registration specification was modified")
    now = now or datetime.now(ZoneInfo("America/New_York"))
    calendar = calendar or NYSECalendar()
    rows = [session.get(OutcomeObservation, i) for i in spec.outcome_ids]
    exclusions: list[str] = []
    cutoff = datetime.fromisoformat(registration.registered_at)
    completed_through = calendar.latest_completed_session(min(cutoff, now))

    def eligible(row: OutcomeObservation | None) -> str | None:
        if row is None:
            return "missing_outcome"
        if row.policy_hash != spec.policy_hash:
            return "policy_mismatch"
        if row.state != "COMPLETE" or row.horizon != "20" or row.end_session is None:
            return "not_complete_primary_horizon"
        if datetime.fromisoformat(row.computed_at) >= cutoff:
            return "outcome_not_frozen_in_registered_manifest"
        if row.end_session > completed_through or row.end_session < row.entry_session:
            return "label_endpoint_not_available_at_registration"
        observation = session.get(StrategyObservation, row.strategy_observation_id)
        candidate = (
            session.get(StrategyCandidate, observation.candidate_id) if observation else None
        )
        if candidate is None or candidate.strategy_version not in spec.strategy_versions:
            return "unregistered_strategy_version"
        if observation and datetime.fromisoformat(observation.observed_at) >= cutoff:
            return "observation_not_available_at_registration"
        manifest = row.payload_json.get("manifest", {})
        stamps = [manifest.get("availability")]
        for key in ("bars", "benchmark_bars"):
            stamps.extend(b.get("source", {}).get("fetched_at") for b in manifest.get(key, []))
        if any(datetime.fromisoformat(stamp) >= cutoff for stamp in stamps if stamp):
            return "source_not_available_at_registration"
        if spec.dataset_manifest["coverage"] in ("prospective", "strict_point_in_time"):
            if manifest.get("coverage") != spec.dataset_manifest["coverage"]:
                return "source_knowledge_coverage_mismatch"
        return None

    usable: list[OutcomeObservation] = []
    for row in rows:
        reason = eligible(row)
        if reason:
            exclusions.append(reason)
        elif row is not None:
            usable.append(row)
    intervals = [
        Interval(r.id, r.entry_session, r.end_session) for r in usable if r.end_session is not None
    ]
    sessions = calendar.sessions(min(f.train_start for f in spec.folds), spec.holdout_end)
    folds = []
    prior_holdout_sessions = [d for d in sessions if d < spec.holdout_start]
    holdout_embargo_start = (
        prior_holdout_sessions[-spec.embargo_sessions]
        if len(prior_holdout_sessions) >= spec.embargo_sessions
        else spec.holdout_start
    )

    def development_eligible(row: OutcomeObservation) -> bool:
        return (
            row.end_session is not None
            and row.end_session < holdout_embargo_start
            and any(
                f.test_start <= row.entry_session <= row.end_session <= f.test_end
                for f in spec.folds
            )
        )

    def holdout_eligible(row: OutcomeObservation) -> bool:
        return (
            row.end_session is not None
            and spec.holdout_start <= row.entry_session <= row.end_session <= spec.holdout_end
        )

    for fold in spec.folds:
        train, test = chronological_split(intervals, fold, sessions, spec.embargo_sessions)
        valid_test = {
            r.id
            for r in usable
            if development_eligible(r)
            and fold.test_start <= r.entry_session
            and r.end_session is not None
            and r.end_session <= fold.test_end
        }
        folds.append({"train_ids": train, "test_ids": [i for i in test if i in valid_test]})
    development_ids = {i for fold in folds for i in fold["test_ids"]}
    development_rows = [r for r in usable if r.id in development_ids]
    holdout_rows = [r for r in usable if holdout_eligible(r)]
    # Explicit IDs freeze accessible evidence. No baseline/cluster inference is manufactured.
    result: dict[str, Any] = {
        "trial_id": trial_id,
        "spec_hash": registration.spec_hash,
        "coverage": spec.dataset_manifest["coverage"],
        "folds": folds,
        "registered_outcome_ids": spec.outcome_ids,
        "holdout_access": "registered_once_consumed",
        "holdout_ids": [r.id for r in holdout_rows],
        "exclusions": exclusions,
        "promotion": "INSUFFICIENT_EVIDENCE",
        "gates_passed": False,
        "limitations": [
            "matched benchmark and eligible-universe baseline unavailable",
            "clustered uncertainty and multiple-testing diagnostic unavailable",
            "ablations require separately frozen observations; no weights changed",
        ],
        "ablations": [{"name": name, "state": "NOT_EVALUABLE"} for name in spec.ablations],
    }

    def evidence(selected: list[OutcomeObservation]) -> list[Evidence]:
        values = []
        episodes: set[str] = set()
        for outcome in selected:
            if outcome.episode_id in episodes:
                continue
            observation = session.get(StrategyObservation, outcome.strategy_observation_id)
            candidate = (
                session.get(StrategyCandidate, observation.candidate_id) if observation else None
            )
            value = outcome.payload_json.get("metrics", {}).get(spec.primary_endpoint)
            if candidate and value is not None:
                episodes.add(outcome.episode_id)
                values.append(Evidence(candidate.security_id, outcome.entry_session, float(value)))
        return values

    primary = evidence(development_rows)
    result["primary_outcome_ids"] = sorted(development_ids)
    result["primary_cohort"] = "out_of_time_development_tests"
    result["holdout_metrics"] = summarize(
        evidence(holdout_rows),
        seed=spec.bootstrap_seed,
        replicates=spec.bootstrap_replicates,
        block_days=spec.block_days,
    )
    result["partition_excluded_ids"] = [
        r.id for r in usable if r.id not in development_ids and r not in holdout_rows
    ]
    result["primary_metrics"] = summarize(
        primary,
        seed=spec.bootstrap_seed,
        replicates=spec.bootstrap_replicates,
        block_days=spec.block_days,
    )
    minimum_episodes = int(spec.gates.get("min_episodes", 100))
    minimum_securities = int(spec.gates.get("min_securities", 30))
    minimum_folds = int(spec.gates.get("min_folds", 3))
    minimum_days = int(spec.gates.get("min_forward_days", 183))
    span = (max(r.entry for r in primary) - min(r.entry for r in primary)).days if primary else 0
    result["gate_diagnostics"] = {
        "episodes": {"actual": len(primary), "required": minimum_episodes},
        "securities": {
            "actual": len({r.security for r in primary}),
            "required": minimum_securities,
        },
        "forward_days": {"actual": span, "required": minimum_days},
        "folds": {"actual": len(folds), "required": minimum_folds},
        "prospective": spec.dataset_manifest["coverage"] == "prospective",
        "cluster_lower_positive": (result["primary_metrics"].get("lower_95") or 0) > 0,
        "stressed_cost_endpoint_verified": False,
        "concentration_cap_verified": False,
        "final_holdout_untouched_before_registration": False,
    }
    result["block_sensitivity"] = {
        str(days): summarize(
            primary, seed=spec.bootstrap_seed, replicates=spec.bootstrap_replicates, block_days=days
        )
        for days in (14, 28, 56)
    }
    result["comparisons"] = {}
    for name, ids in spec.comparison_groups.items():
        selected = [session.get(OutcomeObservation, i) for i in ids]
        group_exclusions = [
            {"outcome_id": i, "reason": reason}
            for i, row in zip(ids, selected, strict=True)
            if (reason := eligible(row)) is not None
        ]
        complete = [
            r for r in selected if eligible(r) is None and r is not None and development_eligible(r)
        ]
        baseline = evidence(complete)
        matched_dates = {r.entry for r in primary} & {r.entry for r in baseline}
        result["comparisons"][name] = {
            "primary": summarize(
                [r for r in primary if r.entry in matched_dates],
                seed=spec.bootstrap_seed,
                replicates=spec.bootstrap_replicates,
                block_days=spec.block_days,
            ),
            "comparison": summarize(
                [r for r in baseline if r.entry in matched_dates],
                seed=spec.bootstrap_seed,
                replicates=spec.bootstrap_replicates,
                block_days=spec.block_days,
            ),
            "matched_entry_dates": len(matched_dates),
            "selection": "registered_explicit_ids",
            "exclusions": group_exclusions,
            "selected_count": len(ids),
            "complete_count": len(complete),
        }
    result["limitations"] = [
        "engineering review gates remain insufficient; no automatic promotion",
        "multiple-testing adjustment and nested parameter selection not implemented",
        "cost stress requires separately registered policy outcomes",
    ]
    phase = "ABORTED" if any(r is None for r in rows) else "COMPLETED"
    event = ValidationTrial(
        trial_id=trial_id,
        registered_at=serialize_timestamp(now),
        parent_registration_event_id=registration.event_id,
        phase=phase,
        spec_hash=registration.spec_hash,
        event_hash=fingerprint({"phase": phase, "result": result}),
        payload_json=result,
    )
    session.add(event)
    session.flush()
    return result
