"""Observed synchronous slices only; no synthetic quotes or extrapolation."""

from datetime import datetime
from typing import Any

from traderadar.options.contracts import OptionContract, OptionQuote


def surface_slice(
    contracts: list[OptionContract],
    quotes: list[OptionQuote],
    asof: datetime,
    max_skew_seconds: int = 30,
) -> dict[str, Any]:
    visible = [q for q in quotes if q.known_at <= asof]
    if not visible:
        return dict(status="UNKNOWN", quote_ids=[], warnings=["NO_OBSERVATIONS"])
    newest = max(q.source_as_of for q in visible)
    selected = [q for q in visible if (newest - q.source_as_of).total_seconds() <= max_skew_seconds]
    ids = {q.contract_id for q in selected}
    return dict(
        status="OBSERVED_SPARSE",
        quote_ids=[q.id for q in selected],
        contract_ids=[c.id for c in contracts if c.id in ids],
        warnings=["NO_EXTRAPOLATION", "NO_IV_HISTORY_INFERRED"],
    )
