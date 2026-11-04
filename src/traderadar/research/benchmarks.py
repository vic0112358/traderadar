"""Explicit point-in-time comparator resolution; no ticker or sector inference."""

from collections.abc import Sequence
from datetime import date, datetime

from .contracts import BenchmarkMapping


def resolve_mapping(
    rows: Sequence[BenchmarkMapping],
    security_id: int,
    role: str,
    asset_type: str,
    session: date,
    cutoff: datetime,
    version: str | None = None,
) -> BenchmarkMapping | None:
    if asset_type == "UNKNOWN" or (asset_type == "ETF" and role == "sector"):
        return None
    eligible = [
        r
        for r in rows
        if r.security_id == security_id
        and r.role == role
        and r.asset_type == asset_type
        and r.effective_from <= session
        and (r.effective_to is None or session < r.effective_to)
        and r.known_at <= cutoff
        and (version is None or r.version == version)
    ]
    # New immutable corrections supersede only after their known-at, never retroactively.
    return max(eligible, key=lambda r: (r.known_at, r.version, r.evidence_hash), default=None)
