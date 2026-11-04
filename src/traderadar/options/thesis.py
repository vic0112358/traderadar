"""Resolve exact immutable strategy observations without consulting mutable latest values."""

import hashlib
import json
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from traderadar.db.models import StrategyObservation
from traderadar.models.trade_thesis import ThesisDraft
from traderadar.options.contracts import Record


class FrozenThesis(Record):
    candidate_id: str
    observation_id: int
    thesis: dict[str, Any]
    snapshot_hash: str
    observation_payload: dict[str, Any]


def resolve_thesis(
    session: Session, candidate_id: str, thesis_id: str | None, asof: datetime
) -> tuple[StrategyObservation, ThesisDraft, FrozenThesis]:
    if not thesis_id or not thesis_id.startswith("strategy-observation:"):
        raise ValueError("UNVERIFIED_THESIS_REFERENCE")
    try:
        identity = int(thesis_id.split(":", 1)[1])
    except ValueError as exc:
        raise ValueError("UNVERIFIED_THESIS_REFERENCE") from exc
    row = session.get(StrategyObservation, identity)
    if row is None or row.candidate_id != candidate_id:
        raise ValueError("THESIS_CANDIDATE_REFERENCE_MISMATCH")
    if row.signal_session > asof.date() or datetime.fromisoformat(row.observed_at) > asof:
        raise ValueError("THESIS_NOT_YET_KNOWN")
    payload = row.payload
    if not payload.get("daily_snapshot") or not payload.get("assessment", {}).get("thesis"):
        raise ValueError("THESIS_SNAPSHOT_UNKNOWN")
    thesis = ThesisDraft.model_validate(payload["assessment"]["thesis"])
    for reference in thesis.target_candidates + (
        [thesis.selected_target] if thesis.selected_target else []
    ):
        known = reference.known_at
        if (isinstance(known, datetime) and (known.tzinfo is None or known > asof)) or (
            not isinstance(known, datetime) and known > asof.date()
        ):
            raise ValueError("THESIS_TARGET_NOT_YET_KNOWN")
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    frozen = FrozenThesis(
        candidate_id=candidate_id,
        observation_id=row.id,
        thesis=thesis.model_dump(mode="json"),
        snapshot_hash=digest,
        observation_payload=payload,
    )
    return row, thesis, frozen
