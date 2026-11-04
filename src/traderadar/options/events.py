"""Point-in-time event revisions; absence never asserts an empty event calendar."""

from datetime import date, datetime

from traderadar.options.contracts import EventObservation


def event_risk(
    events: list[EventObservation], asof: datetime, hold_end: date
) -> tuple[str, list[str]]:
    known = [e for e in events if e.known_at <= asof]
    superseded = {e.supersedes_id for e in known if e.supersedes_id}
    latest = [e for e in known if e.id not in superseded]
    earnings = [e for e in latest if e.event_type.upper() == "EARNINGS"]
    if not earnings:
        return "UNASSESSED", ["EARNINGS_CALENDAR_UNKNOWN"]
    reasons = []
    for e in latest:
        day = e.date or (e.scheduled_at.date() if e.scheduled_at else None)
        if day is None or e.confidence != "CONFIRMED":
            reasons.append("EVENT_DATE_UNCERTAIN")
        elif asof.date() <= day <= hold_end:
            reasons.append(
                "EVENT_OVERLAP" if e.session_timing != "UNKNOWN" else "EVENT_TIMING_UNKNOWN"
            )
    return ("CLEAR" if not reasons else "BLOCKED"), reasons
