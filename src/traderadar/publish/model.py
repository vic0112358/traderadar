"""Site model for a published scan day (pure data; no I/O)."""

import re
from dataclasses import dataclass, field
from typing import Any

from traderadar.publish.charts import ChartSeries, chart_filename
from traderadar.reports.contracts import ScanManifest
from traderadar.strategies.contracts import ScanReport

DISCLAIMER = "Technical screening output only. Not investment advice."


def sanitize_label(label: str) -> str:
    """Lowercase, non-alphanumerics to '-', trimmed, at most 40 characters."""
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40].strip("-")


_SUFFIXES = re.compile(
    r"(\s*-\s*|\s+)(Class\s+[A-Z]\s+)?(Common\s+Stock|Ordinary\s+Shares?|Capital\s+Stock)\s*$"
    r"|(\s*-\s*|\s+)Class\s+[A-Z]\s*$",
    re.IGNORECASE,
)
_ENTITY = re.compile(r"(,\s*|\s+)(Inc\.?|Incorporated|Corporation|Corp\.?)\s*$", re.IGNORECASE)


def short_name(full: str | None) -> str | None:
    """Drop trailing share-class/listing phrases and Inc./Corporation; never return empty."""
    if not full or not full.strip():
        return None
    name = " ".join(full.split())
    previous = None
    while previous != name:
        previous = name
        name = _SUFFIXES.sub("", name).strip(" -,")
        # Keep "Corporation" when it is the only word left after the first word.
        match = _ENTITY.search(name)
        if match and match.start() > 0 and " " in name[: match.start()].strip():
            name = name[: match.start()].strip(" ,")
        elif match and match.start() > 0 and match.group(2).lower().startswith("inc"):
            name = name[: match.start()].strip(" ,")
    return name or " ".join(full.split())


@dataclass
class DayRow:
    symbol: str
    setup: str
    profile: str
    state: str
    phase: str | None
    score: float | None
    score_max: float | None
    watch_state: str | None
    chart_path: str | None
    company: str | None = None
    company_full: str | None = None
    components: list[dict[str, Any]] = field(default_factory=list)
    entry_timing: dict[str, Any] = field(default_factory=dict)
    levels: dict[str, Any] = field(default_factory=dict)


@dataclass
class DayModel:
    scan_id: str
    session: str
    rows: list[DayRow] = field(default_factory=list)
    disclaimer: str = DISCLAIMER
    label: str | None = None


def build_day_model(
    report: ScanReport,
    manifest: ScanManifest,
    watch_states: dict[tuple[int, str], str],
    charts: dict[tuple[int, str], ChartSeries],
    names: dict[int, str] | None = None,
) -> DayModel:
    """Rows follow ranked group order; watch_states and charts key on (security_id, setup)."""
    rows: list[DayRow] = []
    for candidates in report.ranked_candidates.values():
        for c in candidates:
            setup = c.setup.value
            score = c.score
            timing = c.evidence.get("entry_timing")
            timing = dict(timing) if isinstance(timing, dict) else {}
            levels = {
                "target_ema": c.target_ema,
                "target_period": c.target_period,
                "distance_pct": c.distance_pct,
                "invalidation_price": timing.get("invalidation_price"),
            }
            rows.append(
                DayRow(
                    symbol=c.symbol,
                    company=short_name((names or {}).get(c.security_id)),
                    company_full=(names or {}).get(c.security_id),
                    setup=setup,
                    profile=c.profile.value,
                    state=c.state.value,
                    phase=c.phase,
                    score=score.earned_points if score else None,
                    score_max=score.configured_max if score else None,
                    watch_state=watch_states.get((c.security_id, setup)),
                    chart_path=(
                        f"charts/{chart_filename(c.symbol, setup)}"
                        if (c.security_id, setup) in charts
                        else None
                    ),
                    components=[x.model_dump() for x in score.components] if score else [],
                    entry_timing=timing,
                    levels={k: v for k, v in levels.items() if v is not None},
                )
            )
    return DayModel(
        scan_id=manifest.scan_id,
        session=manifest.expected_session.isoformat(),
        rows=rows,
    )
