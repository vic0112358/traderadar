"""Integer paper reservations. Credits never create spendable cash."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from decimal import ROUND_FLOOR, Decimal
from typing import Any

from .contracts import (
    AllocationResult,
    ExactContract,
    PaperAllocation,
    PositionInputSnapshot,
    SelectionRun,
    digest,
    identity,
)


def allocate(
    run: SelectionRun,
    contracts: Sequence[ExactContract],
    *,
    budget: Decimal | str,
    currency: str,
    positions: PositionInputSnapshot | None = None,
    asof: datetime | None = None,
) -> AllocationResult:
    budget = Decimal(str(budget))
    if not budget.is_finite() or budget <= 0:
        raise ValueError("explicit positive finite paper budget required")
    if currency != run.policy.currency:
        raise ValueError("budget currency mismatch")
    asof = asof or run.asof
    if asof.tzinfo is None or asof < run.asof:
        raise ValueError("allocation asof must be aware and not precede selection")
    policy = run.policy
    evidence = list(contracts)
    if len({c.candidate_id for c in evidence}) != len(evidence):
        raise ValueError("multiple exact contracts for a candidate require explicit new selection")
    contract_by_candidate = {c.candidate_id: c for c in evidence}
    sectors = {d.candidate_id: d.constraint_values.get("sector") for d in run.decisions}
    security = {d.candidate_id: d.security_id for d in run.decisions}
    omissions: dict[str, str] = {}
    allocations: list[tuple[str, ExactContract, int, Decimal]] = []
    existing_risk = Decimal(0)
    existing_sectors: defaultdict[str, Decimal] = defaultdict(Decimal)
    if policy.budget_basis == "TOTAL_PAPER":
        if positions is None or positions.known_at > asof or positions.asof != run.asof:
            return _result(
                run, asof, budget, currency, [], {"*": "DATED_POSITIONS_REQUIRED"}, Decimal(0)
            )
        for p in positions.positions:
            if not p.signed_quantity:
                continue
            if (
                p.defined_risk is None
                or p.sector is None
                or p.currency != currency
                or p.signed_quantity < 0
            ):
                return _result(
                    run,
                    asof,
                    budget,
                    currency,
                    [],
                    {"*": "EXISTING_POSITION_RISK_UNKNOWN"},
                    Decimal(0),
                )
            risk = p.defined_risk * p.signed_quantity
            existing_risk += risk
            existing_sectors[p.sector] += risk
    reserved, premiums = existing_risk, Decimal(0)
    max_risk = min(budget, policy.max_defined_risk or budget)
    ceiling = budget / max(1, len(run.ordered_shortlist_ids))
    sector_risk = defaultdict(Decimal, existing_sectors)
    for cid in run.ordered_shortlist_ids:
        c = contract_by_candidate.get(cid)
        reason = None
        if not c:
            reason = "EXACT_CONTRACT_EVIDENCE_REQUIRED"
        elif c.security_id != security[cid] or c.currency != currency:
            reason = "CONTRACT_IDENTITY_OR_CURRENCY_MISMATCH"
        elif c.known_at > asof or not c.eligible:
            reason = "INELIGIBLE_OR_FUTURE_CONTRACT"
        elif not sectors.get(cid):
            reason = "SECTOR_RISK_UNKNOWN"
        if reason:
            omissions[cid] = reason
            continue
        assert c is not None
        unit = c.risk_per_unit + c.fees_per_unit + c.contingency_per_unit
        quantity = min(
            policy.max_contracts_per_underlying,
            c.quoted_size,
            int((min(ceiling, max_risk - reserved) / unit).to_integral_value(rounding=ROUND_FLOOR)),
        )
        if policy.max_premium_per_name is not None and c.premium_per_unit:
            quantity = min(quantity, int(policy.max_premium_per_name // c.premium_per_unit))
        if policy.max_total_premium is not None and c.premium_per_unit:
            quantity = min(
                quantity, int((policy.max_total_premium - premiums) // c.premium_per_unit)
            )
        if quantity <= 0:
            omissions[cid] = "UNAFFORDABLE_OR_QUOTED_SIZE_ZERO"
            continue
        amount = unit * quantity
        allocations.append((cid, c, quantity, amount))
        reserved += amount
        premiums += c.premium_per_unit * quantity
        sector_risk[str(sectors[cid])] += amount
    # Caps are fractions of actual allocated risk, not account budget or name counts.
    # Monotone removals terminate; no silent cap relaxation or forced spending.
    while allocations:
        bad = {
            s
            for s, v in sector_risk.items()
            if reserved and v / reserved > policy.max_sector_fraction
        }
        if not bad:
            break
        index = next(
            (i for i in range(len(allocations) - 1, -1, -1) if sectors[allocations[i][0]] in bad),
            None,
        )
        if index is None:
            for cid, _, _, _ in allocations:
                omissions[cid] = "EXISTING_SECTOR_CONCENTRATION"
            allocations = []
            reserved = existing_risk
            break
        cid, c, q, amount = allocations.pop(index)
        reserved -= amount
        sector_risk[str(sectors[cid])] -= amount
        omissions[cid] = "SECTOR_RISK_CAP_AFTER_INTEGER_ROUNDING"
    output = []
    for cid, c, q, amount in allocations:
        manifest = {
            "policy": policy.model_dump(mode="json"),
            "contract": c.model_dump(mode="json"),
            "budget": str(budget),
            "currency": currency,
            "asof": asof.isoformat(),
            "positions_hash": digest(positions) if positions else None,
            "sector_risk": {s: str(v) for s, v in sector_risk.items()},
            "total_risk": str(reserved),
            "paper_only": True,
        }
        output.append(
            PaperAllocation(
                id=identity((run.id, cid, manifest)),
                run_id=run.id,
                recommendation_id=c.recommendation_id,
                candidate_id=cid,
                legs=c.legs,
                integer_quantity=q,
                assumed_entry_debit_or_credit=c.premium_per_unit
                * q
                * (-1 if c.debit_or_credit == "CREDIT" else 1),
                fees=c.fees_per_unit * q,
                premium_at_risk=c.premium_per_unit * q,
                defined_max_risk=c.risk_per_unit * q,
                budget_reserved=amount,
                allocation_status="PROPOSED",
                entry_policy_version=c.entry_policy_version,
                constraint_manifest=manifest,
            )
        )
    return _result(run, asof, budget, currency, output, omissions, reserved)


def _result(
    run: SelectionRun,
    asof: datetime,
    budget: Decimal,
    currency: str,
    allocations: Sequence[PaperAllocation],
    omissions: dict[str, str],
    reserved: Decimal,
) -> AllocationResult:
    payload: dict[str, Any] = dict(
        run_id=run.id,
        asof=asof,
        budget=budget,
        currency=currency,
        allocations=tuple(allocations),
        omissions=omissions,
        reserved=reserved,
        residual_cash=max(Decimal(0), budget - reserved),
        status="PROPOSED" if allocations else "INFEASIBLE",
    )
    return AllocationResult(id=identity(payload), **payload)
