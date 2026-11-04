"""Causal measurements. Missing data never imply zero correlation or overlap."""

from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import combinations
from math import sqrt
from typing import Any, Literal

from traderadar.market.calendar import NYSECalendar

from .contracts import (
    HoldingsSnapshot,
    PairExposure,
    ReturnSample,
    SectorSnapshot,
    SelectionPolicy,
    identity,
)


def causal_sectors(
    snapshots: Sequence[SectorSnapshot], asof: datetime
) -> dict[int, SectorSnapshot]:
    result = {}
    for s in sorted(snapshots, key=lambda s: (s.known_at, s.asof, s.id)):
        if s.known_at <= asof and s.asof <= asof and s.stale_after >= asof:
            result[s.security_id] = s
    return result


def pair_exposures(
    security_ids: Sequence[int],
    samples: tuple[ReturnSample, ...],
    holdings: tuple[HoldingsSnapshot, ...],
    sectors: tuple[SectorSnapshot, ...],
    asof: datetime,
    policy: SelectionPolicy,
) -> tuple[PairExposure, ...]:
    calendar = NYSECalendar()
    completed = calendar.latest_completed_session(asof)
    # Anchor to completed exchange sessions, independent of which observations were supplied.
    session_window = calendar.sessions(
        completed - timedelta(days=policy.correlation_window_sessions * 3 + 14), completed
    )[-policy.correlation_window_sessions :]
    returns = {}
    for sample in sorted(samples, key=lambda s: (s.known_at, s.id)):
        if sample.known_at <= asof:
            returns[sample.security_id] = sample
    classifications = causal_sectors(sectors, asof)
    funds = {}
    for h in sorted(holdings, key=lambda h: (h.known_at, h.effective_date, h.id)):
        if (
            h.known_at <= asof
            and (h.published_at is None or h.published_at <= asof)
            and h.effective_date <= asof.date()
            and h.stale_after >= asof
            and (asof.date() - h.effective_date).days <= policy.holdings_max_age_days
        ):
            funds[h.fund_security_id] = h
    result = []
    for left, right in combinations(sorted(set(security_ids)), 2):
        a, b = returns.get(left), returns.get(right)
        status: Literal["READY", "INSUFFICIENT", "STALE", "INCOMPATIBLE"] = "INSUFFICIENT"
        corr: float | None = None
        count = 0
        if a and b:
            if a.calendar_id != "XNYS" or (
                a.adjustment_basis,
                a.calendar_id,
                a.currency,
                a.return_definition,
            ) != (
                b.adjustment_basis,
                b.calendar_id,
                b.currency,
                b.return_definition,
            ):
                status = "INCOMPATIBLE"
            else:
                aa = {p.session: p.value for p in a.points if p.session <= asof.date()}
                bb = {p.session: p.value for p in b.points if p.session <= asof.date()}
                dates = [d for d in session_window if d in aa and d in bb]
                count = len(dates)
                if count >= policy.min_pair_observations:
                    x, y = [aa[d] for d in dates], [bb[d] for d in dates]
                    mx, my = sum(x) / count, sum(y) / count
                    vx, vy = sum((v - mx) ** 2 for v in x), sum((v - my) ** 2 for v in y)
                    if vx and vy:
                        corr = max(
                            -1.0,
                            min(
                                1.0, sum((u - mx) * (v - my) for u, v in zip(x, y)) / sqrt(vx * vy)
                            ),
                        )
                        status = "READY"
                if dates and (asof.date() - dates[-1]).days > 7:
                    status, corr = "STALE", None
        sa, sb = classifications.get(left), classifications.get(right)
        sector_match = sa.sector == sb.sector if sa and sb and sa.sector and sb.sector else None
        overlap: float | None = None
        overlap_status = "OVERLAP_UNKNOWN"
        used: list[HoldingsSnapshot] = []
        coverage: dict[str, Any] = {}
        if sa and sb and not sa.is_fund and not sb.is_fund:
            overlap, overlap_status = 0.0, "NOT_APPLICABLE_STOCK_PAIR"
        else:
            ha, hb = funds.get(left), funds.get(right)
            if ha or hb:

                def weights(h: HoldingsSnapshot) -> dict[int, Decimal]:
                    return {c.security_id: c.weight for c in h.constituents}

                if ha and hb:
                    wa, wb = weights(ha), weights(hb)
                    overlap = float(
                        sum((min(wa[k], wb[k]) for k in wa.keys() & wb.keys()), Decimal(0))
                    )
                    used = [ha, hb]
                elif ha and sb and not sb.is_fund:
                    overlap, used = float(weights(ha).get(right, Decimal(0))), [ha]
                elif hb and sa and not sa.is_fund:
                    overlap, used = float(weights(hb).get(left, Decimal(0))), [hb]
                if overlap is not None:
                    coverage = {
                        h.id: {
                            "mapped_weight": str(
                                sum((c.weight for c in h.constituents), Decimal(0))
                            ),
                            "unmapped_weight": str(h.unmapped_weight),
                            "unreported_weight": str(
                                1 - sum((c.weight for c in h.constituents), h.unmapped_weight)
                            ),
                        }
                        for h in used
                    }
                    # Partial disclosure cannot establish absence of overlap.
                    overlap_status = (
                        "READY"
                        if all(
                            sum((c.weight for c in h.constituents), Decimal(0)) == 1 for h in used
                        )
                        else "PARTIAL_DISCLOSURE"
                    )
        payload: dict[str, Any] = dict(
            left_security_id=left,
            right_security_id=right,
            asof=asof,
            return_sample_ids=tuple(s.id for s in (a, b) if s),
            correlation=corr,
            pair_count=count,
            window=policy.correlation_window_sessions,
            status=status,
            sector_match=sector_match,
            holdings_overlap=overlap,
            holdings_snapshot_ids=tuple(h.id for h in used),
            overlap_status=overlap_status,
            coverage=coverage,
        )
        result.append(PairExposure(id=identity(payload), **payload))
    return tuple(result)


def correlation_clusters(
    security_ids: Sequence[int], pairs: Sequence[PairExposure], threshold: float
) -> dict[int, int]:
    parent = {s: s for s in sorted(set(security_ids))}

    def root(s: int) -> int:
        while parent[s] != s:
            s = parent[s]
        return s

    for pair in sorted(pairs, key=lambda p: (p.left_security_id, p.right_security_id)):
        if (
            pair.status == "READY"
            and pair.correlation is not None
            and abs(pair.correlation) >= threshold
        ):
            a, b = root(pair.left_security_id), root(pair.right_security_id)
            parent[max(a, b)] = min(a, b)
    return {s: root(s) for s in parent}
