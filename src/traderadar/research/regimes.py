"""Observable sign regimes and point-in-time denominator-preserving breadth."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field

from .contracts import FrozenRecord, Metric, ready, unknown


def direction(metric: Metric) -> str:
    if metric.status != "READY" or metric.value is None:
        return "UNKNOWN"
    return "UP" if metric.value > 0 else "DOWN" if metric.value < 0 else "FLAT"


class Membership(FrozenRecord):
    security_id: int
    asset_type: Literal["STOCK", "ETF", "UNKNOWN"] = "STOCK"
    effective_from: date
    effective_to: date | None = None
    known_at: datetime
    inactive: bool = False


class UniverseMembership(FrozenRecord):
    scope: str
    version: str
    effective_from: date
    effective_to: date | None = None
    known_at: datetime
    members: tuple[Membership, ...]
    history_complete: bool = False
    delisting_treatment: str = "retain_through_effective_to"
    source: str
    evidence_hash: str


class BreadthSnapshot(FrozenRecord):
    scope: str
    membership_version: str
    expected_count: int
    valid_count: int
    positive_count: int
    missing_count: int
    stale_count: int
    inactive_count: int
    coverage: float | None
    breadth: Metric
    provenance: dict[str, Any] = Field(default_factory=dict)


def compute_breadth(
    membership: UniverseMembership,
    returns: dict[int, Metric],
    *,
    session: date,
    cutoff: datetime,
    minimum_coverage: float = 0.90,
    stale_security_ids: frozenset[int] = frozenset(),
    historical: bool = True,
) -> BreadthSnapshot:
    valid_membership = (
        membership.known_at <= cutoff
        and membership.effective_from <= session
        and (membership.effective_to is None or session < membership.effective_to)
    )
    members = [
        m
        for m in membership.members
        if m.asset_type == "STOCK"
        and m.effective_from <= session
        and (m.effective_to is None or session < m.effective_to)
    ]
    # Unknown member availability remains in the expected denominator.
    if len({m.security_id for m in members}) != len(members):
        raise ValueError("Duplicate point-in-time stock membership")
    valid = [
        m
        for m in members
        if m.known_at <= cutoff
        and m.security_id not in stale_security_ids
        and m.security_id in returns
        and returns[m.security_id].status == "READY"
        and returns[m.security_id].value is not None
        and returns[m.security_id].end == session
    ]
    positive = sum((returns[m.security_id].value or 0) > 0 for m in valid)
    expected, count = len(members), len(valid)
    coverage = count / expected if expected else None
    reason = (
        "MEMBERSHIP_NOT_AVAILABLE"
        if not valid_membership
        else "HISTORICAL_MEMBERSHIP_GAP"
        if historical and not membership.history_complete
        else "EMPTY_UNIVERSE"
        if not expected
        else "INSUFFICIENT_COVERAGE"
        if coverage is None or coverage < minimum_coverage
        else None
    )
    breadth = unknown(reason) if reason else ready(positive / count, end=session)
    return BreadthSnapshot(
        scope=membership.scope,
        membership_version=membership.version,
        expected_count=expected,
        valid_count=count,
        positive_count=positive,
        missing_count=expected - count,
        stale_count=sum(m.security_id in stale_security_ids for m in members),
        inactive_count=sum(m.inactive for m in members),
        coverage=coverage,
        breadth=breadth,
        provenance=membership.model_dump(mode="json", exclude={"members"}),
    )
