"""Pure daily-bar execution, with no invented missing sessions or intraday order."""

import math
from collections.abc import Iterable

from traderadar.outcomes.contracts import Bar, EntryPlan, Label, OutcomePolicy


def valid(bar: Bar) -> bool:
    prices = (bar.open, bar.high, bar.low, bar.close)
    return (
        bar.valid
        and all(math.isfinite(x) and x > 0 for x in prices)
        and bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high
    )


def returns(entry: float, exit_price: float, policy: OutcomePolicy) -> dict[str, float]:
    slip, fee = policy.slippage_bps / 10000, policy.fee_bps / 10000
    return {
        "gross_return": exit_price / entry - 1,
        "net_return": exit_price * (1 - slip) * (1 - fee) / (entry * (1 + slip) * (1 + fee)) - 1,
        "entry_fill": entry * (1 + slip),
        "exit_fill": exit_price * (1 - slip),
    }


def unavailable(entry: EntryPlan) -> str | None:
    if entry.unavailable_reason:
        return "NOT_EVALUABLE"
    if entry.price is None:
        return (
            "CENSORED"
            if entry.censored
            else ("MISSING_DATA" if entry.missing_resolved else "PENDING")
        )
    if not math.isfinite(entry.price) or entry.price <= 0:
        return "NOT_EVALUABLE"
    return None


def evaluate_horizons(
    entry: EntryPlan, bars: Iterable[Bar], horizons: Iterable[int], policy: OutcomePolicy
) -> list[Label]:
    by_date = {bar.session: bar for bar in bars}
    labels = []
    for horizon in horizons:
        if horizon not in (5, 10, 20):
            raise ValueError("Supported horizons are 5, 10, 20")
        dates = entry.sessions[:horizon]
        state = unavailable(entry)
        selected = [by_date.get(d) for d in dates]
        if state is None and (len(dates) < horizon or any(b is None for b in selected)):
            state = (
                "CENSORED"
                if entry.censored
                else ("MISSING_DATA" if entry.missing_resolved else "PENDING")
            )
        if state is None and any(not valid(b) for b in selected if b):
            state = "NOT_EVALUABLE"
        if state:
            labels.append(Label(str(horizon), state, entry.session))
            continue
        assert entry.price is not None
        complete = [b for b in selected if b is not None]
        metrics = returns(entry.price, complete[-1].close, policy)
        metrics.update(
            mfe=max(0.0, max(b.high for b in complete) / entry.price - 1),
            mae=min(0.0, min(b.low for b in complete) / entry.price - 1),
        )
        labels.append(Label(str(horizon), "COMPLETE", entry.session, dates[-1], metrics))
    return labels


def evaluate_barriers(entry: EntryPlan, bars: Iterable[Bar], policy: OutcomePolicy) -> Label:
    state = unavailable(entry)
    if state:
        return Label("POLICY", state, entry.session)
    if entry.stop is None or entry.target is None:
        return Label("POLICY", "NOT_EVALUABLE", entry.session)
    assert entry.price is not None
    if not all(math.isfinite(x) and x > 0 for x in (entry.stop, entry.target)):
        return Label("POLICY", "NOT_EVALUABLE", entry.session)
    if not entry.stop < entry.price < entry.target:
        return Label("POLICY", "NO_ENTRY_GAP_INVALIDATED", entry.session)
    by_date = {b.session: b for b in bars}
    for i, day in enumerate(entry.sessions[: policy.max_sessions], 1):
        bar = by_date.get(day)
        if bar is None:
            break
        if not valid(bar):
            return Label("POLICY", "NOT_EVALUABLE", entry.session)
        reason, price = None, None
        if bar.open <= entry.stop:
            reason, price = "STOP_GAP", bar.open
        elif bar.open >= entry.target:
            reason, price = "TARGET_GAP", bar.open
        elif bar.low <= entry.stop and bar.high >= entry.target:
            return Label(
                "POLICY",
                "AMBIGUOUS",
                entry.session,
                day,
                {
                    "holding_sessions": i,
                    "pessimistic": returns(entry.price, entry.stop, policy),
                    "optimistic": returns(entry.price, entry.target, policy),
                },
            )
        elif bar.low <= entry.stop:
            reason, price = "STOP", entry.stop
        elif bar.high >= entry.target:
            reason, price = "TARGET", entry.target
        elif i == policy.max_sessions:
            reason, price = "TIMEOUT", bar.close
        if price is not None:
            return Label(
                "POLICY",
                "COMPLETE",
                entry.session,
                day,
                {
                    **returns(entry.price, price, policy),
                    "exit_reason": reason,
                    "holding_sessions": i,
                    "exit_price": price,
                },
            )
    return Label(
        "POLICY",
        "CENSORED" if entry.censored else ("MISSING_DATA" if entry.missing_resolved else "PENDING"),
        entry.session,
    )
