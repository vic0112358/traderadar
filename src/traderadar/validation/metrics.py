"""Deterministic security and serial-block bootstrap; never row-IID inference."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from random import Random
from statistics import mean, median
from typing import Any


@dataclass(frozen=True)
class Evidence:
    security: int
    entry: date
    value: float


def summarize(
    rows: Sequence[Evidence], *, seed: int = 0, replicates: int = 1000, block_days: int = 28
) -> dict[str, Any]:
    if not rows:
        return {"state": "INSUFFICIENT_EVIDENCE", "count": 0}
    if block_days < 1 or replicates < 100:
        raise ValueError("Invalid bootstrap settings")
    securities = sorted({r.security for r in rows})
    origin = min(r.entry for r in rows)
    blocks = sorted({(r.entry - origin).days // block_days for r in rows})
    rng = Random(seed)
    estimates: list[float] = []
    for _ in range(replicates):
        security_sample = rng.choices(securities, k=len(securities))
        block_sample = rng.choices(blocks, k=len(blocks))
        values = [
            r.value
            for security in security_sample
            for block in block_sample
            for r in rows
            if r.security == security and (r.entry - origin).days // block_days == block
        ]
        if values:
            estimates.append(mean(values))
    estimates.sort()
    independent = min(len(securities), len(blocks))
    return {
        "state": "ESTIMATED" if independent >= 2 else "INSUFFICIENT_EVIDENCE",
        "count": len(rows),
        "unique_securities": len(securities),
        "date_blocks": len(blocks),
        "effective_cluster_count": independent,
        "mean": mean(r.value for r in rows),
        "median": median(r.value for r in rows),
        "win_rate": sum(r.value > 0 for r in rows) / len(rows),
        "lower_95": estimates[int(0.025 * (len(estimates) - 1))] if independent >= 2 else None,
        "upper_95": estimates[int(0.975 * (len(estimates) - 1))] if independent >= 2 else None,
        "method": "crossed_security_calendar_block_bootstrap",
        "block_days": block_days,
        "seed": seed,
        "replicates": replicates,
    }
