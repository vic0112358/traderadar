"""Offline watch lifecycle; callers own the transaction and commit boundary."""

from datetime import datetime, timedelta
from math import isfinite
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.db.models import StrategyObservation
from traderadar.market.calendar import NYSECalendar
from traderadar.strategies.contracts import CandidateAssessment, ScanReport
from traderadar.watches.contracts import ACTIVE_STATES
from traderadar.watches.models import Watch, WatchAlert, WatchObservation

NY = ZoneInfo("America/New_York")
QUALIFYING = ("DEVELOPING", "TECHNICAL_CONFIRMATION")


def _now(value: datetime | None) -> datetime:
    value = value or datetime.now(NY)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Watch clock must be timezone-aware")
    return value.astimezone(NY)


def _assessment(row: StrategyObservation) -> CandidateAssessment:
    return CandidateAssessment.model_validate(row.payload["assessment"])


def _get(session: Session, watch_id: int) -> Watch:
    row = session.get(Watch, watch_id)
    if row is None:
        raise ValueError(f"Watch {watch_id} does not exist")
    return row


def _serialize(row: Watch) -> dict[str, Any]:
    return {
        **row.payload,
        "id": row.id,
        "candidate_id": row.candidate_id,
        "original_observation_id": row.original_observation_id,
        "state": row.state,
    }


def _transition(session: Session, watch: Watch, state: str, now: datetime, reason: str) -> None:
    watch.state = state
    watch.payload = {**watch.payload, "updated_at": now.isoformat(), "reason": reason}
    existing = session.scalar(
        select(WatchAlert).where(WatchAlert.watch_id == watch.id, WatchAlert.state == state)
    )
    if existing is None:
        session.add(
            WatchAlert(
                watch_id=watch.id,
                state=state,
                payload={"known_at": now.isoformat(), "reason": reason},
            )
        )
    session.flush()


def _expire_one(session: Session, watch: Watch, now: datetime) -> bool:
    if watch.state in ACTIVE_STATES and now >= datetime.fromisoformat(watch.payload["expires_at"]):
        _transition(session, watch, "EXPIRED", now, "WATCH_WINDOW_ELAPSED")
        return True
    return False


def _fresh(row: StrategyObservation, now: datetime) -> bool:
    return (
        not row.reconstructed
        and row.signal_session == NYSECalendar().latest_completed_session(now)
        and datetime.fromisoformat(row.observed_at) <= now
    )


def _update(session: Session, watch: Watch, row: StrategyObservation, now: datetime) -> bool:
    if _expire_one(session, watch, now) or watch.state not in ACTIVE_STATES:
        return False
    if datetime.fromisoformat(
        row.observed_at
    ) > now or row.signal_session > NYSECalendar().latest_completed_session(now):
        return False
    if row.signal_session.isoformat() < watch.payload["last_signal_session"]:
        return False
    if (
        session.scalar(
            select(WatchObservation.id).where(
                WatchObservation.watch_id == watch.id,
                WatchObservation.strategy_observation_id == row.id,
            )
        )
        is not None
    ):
        return False
    last_observed = watch.payload.get("last_observed_at")
    if (
        last_observed is not None
        and row.signal_session.isoformat() == watch.payload["last_signal_session"]
        and (datetime.fromisoformat(row.observed_at), row.id)
        < (datetime.fromisoformat(last_observed), watch.payload["last_observation_id"])
    ):
        return False
    a = _assessment(row)
    snapshot = row.payload.get("daily_snapshot") or {}
    close = snapshot.get("values", {}).get("close") or {}
    original_snapshot = watch.payload.get("daily_snapshot") or {}
    contract_keys = ("adjustment_version", "calculation_version", "configuration_fingerprint")
    same_contract = all(
        original_snapshot.get(key) and snapshot.get(key) == original_snapshot.get(key)
        for key in contract_keys
    )
    valid = (
        same_contract
        and _fresh(row, now)
        and a.state != "NOT_EVALUABLE"
        and snapshot.get("session_date") == row.signal_session.isoformat()
        and bool(original_snapshot.get("adjustment_version"))
        and snapshot.get("adjustment_version") == original_snapshot.get("adjustment_version")
        and close.get("status") == "READY"
        and isinstance(close.get("value"), (float, int))
        and isfinite(close["value"])
        and close["value"] > 0
    )
    state = watch.state
    reason = "STALE_OR_MISSING_COMPLETED_INPUTS" if same_contract else "FEATURE_CONTRACT_CHANGED"
    if valid:
        invalidation = watch.payload.get("invalidation_price")
        if invalidation is not None and close["value"] < invalidation:
            state, reason = "INVALIDATED", "CLOSE_BELOW_FROZEN_INVALIDATION"
        elif a.state == "TECHNICAL_CONFIRMATION":
            state, reason = "TECHNICAL_CONFIRMED", "TECHNICAL_CONFIRMATION_ONLY"
        elif a.state == "DEVELOPING":
            state, reason = "DEVELOPING", "SETUP_DEVELOPING"
        else:
            state, reason = "WATCHING", "NO_SETUP_WITHOUT_FROZEN_INVALIDATION_BREACH"
    score = a.score.model_dump(mode="json") if a.score else None
    payload = {
        **watch.payload,
        "last_signal_session": row.signal_session.isoformat(),
        "current_score": score,
        "last_observed_at": row.observed_at,
        "last_observation_id": row.id,
        "current_score_contract": a.score_contract,
    }
    best = payload.get("best_score")
    if (
        score
        and a.score_contract == payload["score_contract"]
        and (
            best is None
            or (
                score.get("technical_normalized") is not None
                and (
                    best.get("technical_normalized") is None
                    or score["technical_normalized"] > best["technical_normalized"]
                )
            )
        )
    ):
        payload["best_score"] = score
    watch.payload = payload
    session.add(
        WatchObservation(
            watch_id=watch.id,
            strategy_observation_id=row.id,
            payload={
                "known_at": now.isoformat(),
                "state": state,
                "reason": reason,
                "source": row.payload,
            },
        )
    )
    _transition(session, watch, state, now, reason)
    return True


def _create(session: Session, row: StrategyObservation, days: int, now: datetime) -> Watch:
    a = _assessment(row)
    if a.state not in QUALIFYING or not _fresh(row, now):
        raise ValueError("Observation must be current, completed, qualifying and unreconstructed")
    prior = list(session.scalars(select(Watch).where(Watch.candidate_id == row.candidate_id)))
    for watch in prior:
        _expire_one(session, watch, now)
        if watch.state in ACTIVE_STATES:
            _update(session, watch, row, now)
            return watch
    if any(row.signal_session.isoformat() <= w.payload["last_signal_session"] for w in prior):
        raise ValueError("A terminal watch requires a strictly later signal session to rearm")
    score = a.score.model_dump(mode="json") if a.score else None
    invalidation = a.thesis.invalidation_price if a.thesis else None
    if invalidation is not None and (not isfinite(invalidation) or invalidation <= 0):
        invalidation = None
    watch = Watch(
        candidate_id=row.candidate_id,
        original_observation_id=row.id,
        state="WATCHING",
        payload={
            "symbol": a.symbol,
            "profile": a.profile.value,
            "setup": a.setup.value,
            "signal_session": row.signal_session.isoformat(),
            "last_signal_session": row.signal_session.isoformat(),
            "discovered_at": now.isoformat(),
            "expires_at": (now + timedelta(days=days)).isoformat(),
            "thesis": a.thesis.model_dump(mode="json") if a.thesis else None,
            "invalidation_price": invalidation,
            "score_contract": a.score_contract,
            "initial_score": score,
            "current_score": score,
            "best_score": score,
            "daily_snapshot": row.payload.get("daily_snapshot"),
        },
    )
    session.add(watch)
    session.flush()
    _update(session, watch, row, now)
    return watch


def add(
    session: Session, observation_id: int, *, days: int = 7, now: datetime | None = None
) -> dict[str, Any]:
    if days <= 0:
        raise ValueError("Watch days must be positive")
    row = session.get(StrategyObservation, observation_id)
    if row is None:
        raise ValueError(f"Observation {observation_id} does not exist")
    return _serialize(_create(session, row, days, _now(now)))


def consume_report(
    session: Session, report: ScanReport, *, now: datetime | None = None
) -> dict[str, Any]:
    clock = _now(now)
    result = {"created": 0, "updated": 0, "ignored": 0, "expired": 0}
    rows = [
        session.get(StrategyObservation, a.observation_id)
        for a in report.assessments
        if a.observation_id is not None
    ]
    for row in sorted(
        (r for r in rows if r is not None),
        key=lambda r: (r.signal_session, datetime.fromisoformat(r.observed_at), r.id),
    ):
        watch = session.scalar(
            select(Watch).where(
                Watch.candidate_id == row.candidate_id, Watch.state.in_(ACTIVE_STATES)
            )
        )
        if watch is not None and _expire_one(session, watch, clock):
            result["expired"] += 1
            watch = None
        if watch is not None:
            changed = _update(session, watch, row, clock)
            result["updated" if changed else "ignored"] += 1
        elif (
            report.expected_session == NYSECalendar().latest_completed_session(clock)
            and _assessment(row).state in QUALIFYING
            and _fresh(row, clock)
        ):
            prior = list(
                session.scalars(select(Watch).where(Watch.candidate_id == row.candidate_id))
            )
            if any(
                row.signal_session.isoformat() <= w.payload["last_signal_session"] for w in prior
            ):
                result["ignored"] += 1
            else:
                _create(session, row, 7, clock)
                result["created"] += 1
        else:
            result["ignored"] += 1
    return result


def list_watches(session: Session, *, include_terminal: bool = False) -> list[dict[str, Any]]:
    query = select(Watch).order_by(Watch.id)
    if not include_terminal:
        query = query.where(Watch.state.in_(ACTIVE_STATES))
    return [_serialize(w) for w in session.scalars(query)]


def alerts(session: Session, watch_id: int | None = None) -> list[dict[str, Any]]:
    query = select(WatchAlert).order_by(WatchAlert.id)
    if watch_id is not None:
        query = query.where(WatchAlert.watch_id == watch_id)
    return [
        {"id": a.id, "watch_id": a.watch_id, "state": a.state, **a.payload}
        for a in session.scalars(query)
    ]


def show(session: Session, watch_id: int) -> dict[str, Any]:
    result = _serialize(_get(session, watch_id))
    result["observations"] = [
        {"id": o.id, "strategy_observation_id": o.strategy_observation_id, **o.payload}
        for o in session.scalars(
            select(WatchObservation)
            .where(WatchObservation.watch_id == watch_id)
            .order_by(WatchObservation.id)
        )
    ]
    result["alerts"] = alerts(session, watch_id)
    return result


def close(session: Session, watch_id: int, *, now: datetime | None = None) -> dict[str, Any]:
    watch = _get(session, watch_id)
    clock = _now(now)
    if not _expire_one(session, watch, clock) and watch.state in ACTIVE_STATES:
        _transition(session, watch, "CLOSED", clock, "MANUALLY_CLOSED")
    return _serialize(watch)


def expire(session: Session, *, now: datetime | None = None) -> dict[str, Any]:
    clock = _now(now)
    count = sum(
        _expire_one(session, w, clock)
        for w in list(session.scalars(select(Watch).where(Watch.state.in_(ACTIVE_STATES))))
    )
    return {"expired": count}
