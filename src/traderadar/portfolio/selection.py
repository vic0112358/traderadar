"""Preserve raw technical ordering, then apply an explained greedy heuristic."""

import inspect
from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from traderadar.strategies.contracts import CandidateAssessment
from traderadar.strategies.scoring import ranked_groups, ranking_score

from .contracts import (
    HoldingsSnapshot,
    PositionInputSnapshot,
    ReturnSample,
    SectorSnapshot,
    SelectionDecision,
    SelectionPolicy,
    SelectionRun,
    digest,
    identity,
)
from .exposure import causal_sectors, correlation_clusters, pair_exposures


def candidate_identity(candidate: CandidateAssessment) -> str:
    return candidate.candidate_id or identity(candidate)


def assess_cohort(
    candidates: list[CandidateAssessment],
    *,
    asof: datetime,
    policy: SelectionPolicy,
    returns: Sequence[ReturnSample] = (),
    holdings: Sequence[HoldingsSnapshot] = (),
    sectors: Sequence[SectorSnapshot] = (),
    positions: PositionInputSnapshot | None = None,
    shared_report_id: str | None = None,
    full_input_revision: str | None = None,
) -> SelectionRun:
    if asof.tzinfo is None:
        raise ValueError("timezone-aware asof required")
    if len({candidate_identity(c) for c in candidates}) != len(candidates):
        raise ValueError("duplicate candidate identities")
    if any(c.signal_session > asof.date() for c in candidates):
        raise ValueError("future candidate cannot enter causal selection")
    if positions and (positions.known_at > asof or positions.asof > asof):
        raise ValueError("future position snapshot")
    key = f"{policy.strategy_profile}:{policy.score_contract}"
    raw = ranked_groups(candidates).get(key, [])[: policy.raw_limit]
    ids = [candidate_identity(c) for c in raw]
    securities = [c.security_id for c in raw]
    if positions:
        securities += [p.security_id for p in positions.positions if p.signed_quantity]
    pairs = pair_exposures(
        securities, tuple(returns), tuple(holdings), tuple(sectors), asof, policy
    )
    clusters = correlation_clusters(securities, pairs, policy.correlation_threshold)
    lookup = {frozenset((p.left_security_id, p.right_security_id)): p for p in pairs}
    classification = causal_sectors(sectors, asof)
    selected: list[str] = []
    decisions: list[SelectionDecision] = []
    counts: Counter[int] = Counter()
    selected_security = []
    if positions:
        selected_security = [p.security_id for p in positions.positions if p.signed_quantity]
        counts.update(clusters[s] for s in selected_security)
    for rank, candidate in enumerate(raw, 1):
        cid, sid = candidate_identity(candidate), candidate.security_id
        reasons, conflicts, unknown = [], [], False
        if len(selected) >= policy.shortlist_limit:
            reasons.append("SHORTLIST_LIMIT")
        if sid in selected_security:
            reasons.append("DUPLICATE_UNDERLYING")
        if counts[clusters[sid]] >= policy.max_cluster_names:
            reasons.append("CORRELATION_CLUSTER_CAP")
        sector = classification.get(sid)
        if sector is None or not sector.sector:
            unknown = True
            reasons.append("SECTOR_UNKNOWN")
        for other in selected_security:
            if sid == other:
                continue
            pair = lookup[frozenset((sid, other))]
            if pair.status != "READY":
                unknown = True
                reasons.append("CORRELATION_UNKNOWN")
            if pair.overlap_status not in ("READY", "NOT_APPLICABLE_STOCK_PAIR"):
                unknown = True
                reasons.append("OVERLAP_UNKNOWN")
            if (
                pair.holdings_overlap is not None
                and pair.holdings_overlap >= policy.holdings_overlap_threshold
            ):
                reasons.append("HOLDINGS_OVERLAP_CAP")
                conflicts.append(str(other))
        # A fund without usable holdings remains unresolved even as the first selection.
        if sector and sector.is_fund:
            valid = [
                h
                for h in holdings
                if h.fund_security_id == sid
                and h.known_at <= asof
                and (h.published_at is None or h.published_at <= asof)
                and h.effective_date <= asof.date()
                and h.stale_after >= asof
                and (asof.date() - h.effective_date).days <= policy.holdings_max_age_days
                and sum(c.weight for c in h.constituents) == 1
            ]
            if not valid:
                unknown = True
                reasons.append("OVERLAP_UNKNOWN")
        status: Literal["SELECTED", "EXCLUDED", "UNKNOWN"]
        blocking = [r for r in reasons if not r.endswith("_UNKNOWN")]
        if unknown and policy.unknown_exposure_policy == "REVIEW_REQUIRED":
            status = "UNKNOWN" if not blocking else "EXCLUDED"
        elif blocking:
            status = "EXCLUDED"
        else:
            status = "SELECTED"
            selected.append(cid)
            selected_security.append(sid)
            counts[clusters[sid]] += 1
            reasons.append(
                "PARTIAL_COVERAGE_SIMULATION" if unknown else "FEASIBLE_GREEDY_SELECTION"
            )
        decisions.append(
            SelectionDecision(
                candidate_id=cid,
                security_id=sid,
                raw_rank=rank,
                selected_rank=len(selected) if status == "SELECTED" else None,
                status=status,
                reason_codes=tuple(dict.fromkeys(reasons)),
                conflicts_with_ids=tuple(conflicts),
                constraint_values={
                    "cluster": clusters[sid],
                    "sector": sector.sector if sector else None,
                    "sector_risk_cap": "DEFERRED_TO_ALLOCATION",
                    "ranking_score": ranking_score(candidate.score),
                },
            )
        )
    raw_set = set(ids)
    for candidate in candidates:
        cid = candidate_identity(candidate)
        if cid not in raw_set:
            decisions.append(
                SelectionDecision(
                    candidate_id=cid,
                    security_id=candidate.security_id,
                    raw_rank=None,
                    status="EXCLUDED",
                    reason_codes=(
                        "OUTSIDE_RAW_TOP_20"
                        if candidate.profile.value == policy.strategy_profile
                        and candidate.score_contract == policy.score_contract
                        else "INCOMPARABLE_SCORE_GROUP",
                    ),
                )
            )
    manifest = dict(
        candidates=[c.model_dump(mode="json") for c in candidates],
        policy=policy.model_dump(mode="json"),
        asof=asof.isoformat(),
        returns=[r.model_dump(mode="json") for r in returns],
        holdings=[h.model_dump(mode="json") for h in holdings],
        sectors=[s.model_dump(mode="json") for s in sectors],
        positions=positions.model_dump(mode="json") if positions else None,
        ranking_formula="FRESHNESS_MULTIPLIER_V1",
        ranking_source_hash=digest(inspect.getsource(ranking_score)),
        shared_report_id=shared_report_id,
        full_input_revision=full_input_revision,
    )
    input_hash = digest(manifest)
    return SelectionRun(
        id=identity(manifest),
        shared_report_id=shared_report_id,
        asof=asof,
        policy=policy,
        raw_rank_ids=tuple(ids),
        ordered_shortlist_ids=tuple(selected),
        decisions=tuple(decisions),
        pair_exposures=pairs,
        clusters=clusters,
        status="COMPLETE"
        if len(selected) == policy.shortlist_limit
        else "PARTIAL"
        if selected
        else "INFEASIBLE",
        input_manifest_hash=input_hash,
    )
