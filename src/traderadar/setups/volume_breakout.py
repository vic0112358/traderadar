"""Fresh completed-session breakout against a frozen prior-session high."""

import math
from typing import Any

from traderadar.strategies.config import LongCallConfig
from traderadar.strategies.contracts import StrategyInput
from traderadar.strategies.scoring import number


def evaluate_breakout(
    inputs: StrategyInput, config: LongCallConfig
) -> tuple[str, list[str], dict[str, bool | None], dict[str, Any]]:
    prior = [b for b in inputs.bars if b.session_date < inputs.signal_session][
        -config.resistance_lookback :
    ]
    if len(prior) != config.resistance_lookback or any(
        b.high is None or not math.isfinite(b.high) or b.high <= 0 for b in prior
    ):
        return "NOT_EVALUABLE", ["BREAKOUT_CONTEXT_INCOMPLETE"], {}, {}
    resistance = max(float(b.high) for b in prior if b.high is not None)
    previous_close = prior[-1].close
    close, rvol, k, previous = (
        number(inputs, key) for key in ("close", "rvol20", "stochrsi_k3", "previous_stochrsi_k")
    )
    evidence = {
        "resistance": resistance,
        "reference": "PRIOR_20_SESSION_HIGH",
        "sessions": [b.session_date.isoformat() for b in prior],
        "previous_close": previous_close,
        "rvol20": rvol,
        "previous_k": previous,
        "current_k": k,
        "current_volume": number(inputs, "volume"),
        "previous20_mean_volume": number(inputs, "rvol20_baseline"),
        "volume_interpretation": "PARTICIPATION_NOT_PROVEN_BUYING_FLOW",
    }
    if (
        close is None
        or rvol is None
        or previous_close is None
        or not math.isfinite(previous_close)
        or (config.require_stochrsi_rising and (k is None or previous is None))
    ):
        return "NOT_EVALUABLE", ["BREAKOUT_REQUIRED_EVIDENCE_UNAVAILABLE"], {}, evidence
    threshold = resistance * (1 + config.breakout_buffer_pct / 100)
    evidence["threshold"] = threshold
    if (
        previous_close > threshold
        or (config.require_close_above_resistance and close <= threshold)
        or rvol < config.min_relative_volume
        or (
            config.require_stochrsi_rising
            and k is not None
            and previous is not None
            and k <= previous
        )
    ):
        return "NO_SETUP", ["BREAKOUT_MEMBERSHIP_NOT_MET"], {}, evidence
    op, hi, lo = (number(inputs, key) for key in ("open", "high", "low"))
    conditions = {
        "bullish_body": close > op if op is not None else None,
        "top_quarter_close": close >= lo + 0.75 * (hi - lo)
        if hi is not None and lo is not None and hi > lo
        else None,
    }
    return (
        ("TECHNICAL_CONFIRMATION" if all(v is True for v in conditions.values()) else "DEVELOPING"),
        [],
        conditions,
        evidence,
    )
