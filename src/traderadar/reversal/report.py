"""Preregistered out-of-sample report for the fitted reversal score.

The trial is registered before any holdout row is read or scored. The model is
fit on training-period rows only and evaluated on test-period rows only.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from math import ceil
from typing import Any

from sqlalchemy.orm import Session

from traderadar.reversal.dataset import SignalRow
from traderadar.reversal.fit import WeightModel, predict, ridge_fit, split_dates
from traderadar.reversal.signals import SIGNAL_NAMES
from traderadar.validation.metrics import Evidence, summarize
from traderadar.validation.service import register, run

HORIZON = 20  # default forward horizon
MIN_SAMPLES = 200
CAVEATS = [
    "Universe current eligible set, not historical listing; results may optimistic.",
]


def non_overlapping(
    rows: list[SignalRow], *, horizon: int, sessions: list[date] | None = None
) -> list[SignalRow]:
    """Per security keep the first date, then each date at least ``horizon`` sessions later."""
    ordered = sorted(sessions if sessions is not None else {r.session for r in rows})
    index = {d: i for i, d in enumerate(ordered)}
    by_security: dict[int, list[SignalRow]] = defaultdict(list)
    for row in rows:
        by_security[row.security_id].append(row)
    kept: list[SignalRow] = []
    for group in by_security.values():
        last: int | None = None
        for row in sorted(group, key=lambda r: r.session):
            i = index[row.session]
            if last is None or i - last >= horizon:
                kept.append(row)
                last = i
    return kept


def adopt_decision(*, top_mean: float, lower_95: float | None, non_overlapping_count: int) -> bool:
    return (
        top_mean > 0
        and lower_95 is not None
        and lower_95 > 0
        and non_overlapping_count >= MIN_SAMPLES
    )


def _fwd(row: SignalRow, horizon: int) -> float | None:
    return row.fwd_excess_20 if horizon == 20 else row.fwd_excess_10


def _top_decile(scored: list[tuple[SignalRow, float]]) -> list[SignalRow]:
    if not scored:
        return []
    values = sorted(score for _, score in scored)
    threshold = values[ceil(0.9 * (len(values) - 1))]
    return [row for row, score in scored if score >= threshold]


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def evaluate(rows: list[SignalRow], model: WeightModel) -> dict[str, Any]:
    """Score test rows only; the caller must pass test-period rows."""
    horizon = model.horizon
    usable = [r for r in rows if _fwd(r, horizon) is not None]
    scored = [(r, s) for r in usable if (s := predict(model, r)) is not None]
    top = _top_decile(scored)
    sessions = sorted({r.session for r, _ in scored})
    sample = non_overlapping(top, horizon=horizon, sessions=sessions)
    excess = [float(_fwd(r, horizon)) for r in top]  # type: ignore[arg-type]
    top_mean = _mean(excess)
    bootstrap = summarize(
        [Evidence(r.security_id, r.session, float(_fwd(r, horizon))) for r in top],  # type: ignore[arg-type]
        seed=0,
        replicates=1000,
        block_days=28,
    )
    per_signal: dict[str, dict[str, Any]] = {}
    for name in SIGNAL_NAMES:
        singles = [
            (r, (value - model.means[name]) / model.scales[name])
            for r, _ in scored
            if (value := r.signals.get(name)) is not None
        ]
        top_single = _top_decile(singles)
        picked = [float(_fwd(r, horizon)) for r in top_single]  # type: ignore[arg-type]
        single_count = len(non_overlapping(top_single, horizon=horizon, sessions=sessions))
        per_signal[name] = {
            "top_decile_mean_excess": _mean(picked),
            "hit_rate": sum(v > 0 for v in picked) / len(picked) if picked else 0.0,
            "count": len(picked),
            "non_overlapping_count": single_count,
            "inconclusive": single_count < MIN_SAMPLES,
        }
    return {
        "top_decile_mean_excess": top_mean,
        "bootstrap": bootstrap,
        "non_overlapping_count": len(sample),
        "hit_rate": sum(v > 0 for v in excess) / len(excess) if excess else 0.0,
        "adopt": adopt_decision(
            top_mean=top_mean,
            lower_95=bootstrap.get("lower_95"),
            non_overlapping_count=len(sample),
        ),
        "per_signal": per_signal,
        "test_rows": len(scored),
        "caveats": list(CAVEATS),
    }


def build_report(
    session: Session,
    *,
    rows: list[SignalRow],
    trial_spec: dict[str, Any],
    horizon: int = HORIZON,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Register the trial, fit on train rows, evaluate on test rows, then run."""
    if horizon not in (10, 20):
        raise ValueError("horizon must be 10 or 20")
    trial = register(session, trial_spec, now=now)  # raises on an invalid spec, before any scoring
    embargo = int(trial.payload_json["embargo_sessions"])
    holdout_start = date.fromisoformat(trial.payload_json["holdout_start"])
    holdout_end = date.fromisoformat(trial.payload_json["holdout_end"])
    train, test = split_dates([r.session for r in rows], embargo_sessions=embargo)
    if not train.end < holdout_start <= test.entry or test.end > holdout_end:
        raise ValueError("Registered holdout window does not contain the test period")
    train_rows = [r for r in rows if train.entry <= r.session <= train.end]
    test_rows = [r for r in rows if test.entry <= r.session <= test.end]
    model = ridge_fit(train_rows, horizon=horizon)
    report = evaluate(test_rows, model)
    validation = run(session, trial.trial_id, now=now)
    report.update(
        {
            "trial_id": trial.trial_id,
            "spec_hash": trial.spec_hash,
            "train_period": [train.entry.isoformat(), train.end.isoformat()],
            "test_period": [test.entry.isoformat(), test.end.isoformat()],
            "model": {
                "weights": model.weights,
                "intercept": model.intercept,
                "alpha": model.alpha,
                "horizon": model.horizon,
            },
            "validation": validation,
        }
    )
    return report
