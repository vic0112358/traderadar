"""Offline collection using frozen strategy evidence and cached prices only."""

from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.db.models import DailyPrice, Security, StrategyCandidate, StrategyObservation
from traderadar.market.calendar import NYSECalendar
from traderadar.outcomes.contracts import Bar, EntryPlan, OutcomePolicy
from traderadar.outcomes.engine import evaluate_barriers, evaluate_horizons
from traderadar.outcomes.repository import resolve_episode, save_label


def collect(
    session: Session,
    through: date,
    *,
    policy: OutcomePolicy | None = None,
    calendar: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    policy = policy or OutcomePolicy()
    calendar = calendar or NYSECalendar()
    now = now or datetime.now(ZoneInfo("America/New_York"))
    if now.tzinfo is None:
        raise ValueError("Aware clock required")
    through = min(through, calendar.latest_completed_session(now))
    counts: dict[str, Any] = {
        "observations": 0,
        "confirmed": 0,
        "excluded": 0,
        "persisted": 0,
        "reused": 0,
        "selected_outcome_ids": [],
        "knowledge_coverage": "reconstructed_current_universe",
    }
    rows = list(
        session.scalars(
            select(StrategyObservation)
            .where(StrategyObservation.signal_session <= through)
            .order_by(
                StrategyObservation.signal_session,
                StrategyObservation.observed_at,
                StrategyObservation.id,
            )
        )
    )
    # First frozen decision for a session; revisions cannot replace a live decision.
    seen: set[tuple[str, date]] = set()
    processed: set[str] = set()
    for observation in rows:
        if datetime.fromisoformat(observation.observed_at) > now:
            continue
        key = (observation.candidate_id, observation.signal_session)
        if key in seen:
            continue
        seen.add(key)
        counts["observations"] += 1
        if observation.state != "TECHNICAL_CONFIRMATION":
            counts["excluded"] += 1
            continue
        assessment = observation.payload.get("assessment", {})
        eligibility = observation.payload.get("inputs", {}).get("eligibility_evidence", {})
        if eligibility.get("eligible") is False:
            counts["excluded"] += 1
            continue
        counts["confirmed"] += 1
        episode = resolve_episode(session, observation, calendar.sessions, now)
        if episode.episode_id in processed:
            continue
        processed.add(episode.episode_id)
        anchor = session.get(StrategyObservation, episode.anchor_observation_id)
        assert anchor is not None
        observation = anchor
        assessment = observation.payload.get("assessment", {})
        candidate = session.get(StrategyCandidate, observation.candidate_id)
        assert candidate is not None
        availability = datetime.fromisoformat(observation.observed_at)
        # Use actual availability even for legacy rows: never synthesize an old live fill.
        available_day = availability.astimezone(ZoneInfo("America/New_York")).date()
        intended = calendar.sessions(
            observation.signal_session + timedelta(days=1),
            observation.signal_session + timedelta(days=14),
        )[0]
        possible = calendar.sessions(
            max(observation.signal_session + timedelta(days=1), available_day),
            available_day + timedelta(days=100),
        )
        eligible = []
        for day in possible:
            opening = calendar.calendar.session_open(day.isoformat()).to_pydatetime()
            if opening > availability:
                eligible.append(day)
        entry_day = eligible[0]
        dates = tuple(calendar.sessions(entry_day, entry_day + timedelta(days=60))[:20])
        price_rows = list(
            session.scalars(
                select(DailyPrice)
                .where(
                    DailyPrice.security_id == candidate.security_id,
                    DailyPrice.date >= observation.signal_session,
                    DailyPrice.date <= through,
                )
                .order_by(DailyPrice.date, DailyPrice.provider)
            )
        )
        by_date: dict[date, DailyPrice] = {}
        for price in price_rows:
            if datetime.fromisoformat(price.fetched_at) > now:
                continue
            by_date.setdefault(price.date, price)
        bars = [
            Bar(
                p.date,
                p.open,
                p.high,
                p.low,
                p.close,
                {
                    "row_id": p.id,
                    "provider": p.provider,
                    "fetched_at": p.fetched_at,
                    "splits": p.splits,
                    "adjusted_close": p.adjusted_close,
                },
            )
            for p in by_date.values()
        ]
        # Cached OHLC adjustment convention is not verified. Do not silently use adj-close ratios
        # (which may include dividends). Split crossings require verified transforms.
        thesis = assessment.get("thesis") or {}
        target = (thesis.get("selected_target") or {}).get("price")
        stop = thesis.get("invalidation_price")
        first = by_date.get(entry_day)
        entry = EntryPlan(
            entry_day,
            dates,
            first.open if first else None,
            stop,
            target,
        )
        manifest = {
            "observation_id": observation.id,
            "observation_input": observation.input_fingerprint,
            "policy": asdict(policy),
            "intended_session": intended.isoformat(),
            "eligible_session": entry_day.isoformat(),
            "availability": observation.observed_at,
            "coverage": "reconstructed_current_universe",
            "historical_live": False,
            "limitations": [
                "historical membership and source availability unverified",
                "cached OHLC assumed coherent; split crossings unavailable",
                "benchmark and eligible-universe baseline unavailable",
            ],
            "bars": [{**asdict(b), "session": b.session.isoformat()} for b in bars],
            "sessions": [d.isoformat() for d in dates],
            "stop": stop,
            "target": target,
        }
        # Each label depends only on its own entry-to-endpoint interval. A later split
        # cannot invalidate an already closed label. Policy barriers additionally depend
        # on the signal-to-entry basis because they were frozen before execution.
        evaluation_bars = [
            replace(b, valid=False) if b.source["splits"] not in (None, 0, 1) else b for b in bars
        ]
        labels = evaluate_horizons(entry, evaluation_bars, (5, 10, 20), policy)
        benchmark_security = session.scalar(select(Security).where(Security.symbol == "SPY"))
        benchmark_bars: list[Bar] = []
        if benchmark_security is not None:
            benchmark_rows = list(
                session.scalars(
                    select(DailyPrice)
                    .where(
                        DailyPrice.security_id == benchmark_security.id,
                        DailyPrice.date >= entry_day,
                        DailyPrice.date <= through,
                    )
                    .order_by(DailyPrice.date, DailyPrice.provider)
                )
            )
            benchmark_dates: set[date] = set()
            for p in benchmark_rows:
                if datetime.fromisoformat(p.fetched_at) > now:
                    continue
                if p.date not in benchmark_dates:
                    benchmark_dates.add(p.date)
                    benchmark_bars.append(
                        Bar(
                            p.date,
                            p.open,
                            p.high,
                            p.low,
                            p.close,
                            {"row_id": p.id, "provider": p.provider, "fetched_at": p.fetched_at},
                            valid=p.splits in (None, 0, 1),
                        )
                    )
        benchmark_first = next((b for b in benchmark_bars if b.session == entry_day), None)
        benchmark_entry = EntryPlan(
            entry_day, dates, benchmark_first.open if benchmark_first else None
        )
        benchmark_labels = evaluate_horizons(benchmark_entry, benchmark_bars, (5, 10, 20), policy)
        manifest["benchmark_bars"] = [
            {**asdict(b), "session": b.session.isoformat()} for b in benchmark_bars
        ]
        for label, benchmark in zip(labels, benchmark_labels, strict=True):
            if label.state == benchmark.state == "COMPLETE":
                label.metrics["benchmark_gross_return"] = benchmark.metrics["gross_return"]
                label.metrics["benchmark_net_return"] = benchmark.metrics["net_return"]
                label.metrics["net_benchmark_relative_return"] = (
                    label.metrics["net_return"] - benchmark.metrics["net_return"]
                )
            else:
                label.metrics["benchmark_state"] = benchmark.state
        barrier_basis_unknown = any(
            observation.signal_session < b.session <= entry_day
            and b.source["splits"] not in (None, 0, 1)
            for b in bars
        )
        policy_entry = (
            replace(entry, unavailable_reason="unverified_frozen_barrier_basis")
            if barrier_basis_unknown
            else entry
        )
        labels.append(evaluate_barriers(policy_entry, evaluation_bars, policy))
        for label in labels:
            if label.horizon == "POLICY":
                endpoint = label.end_session or dates[-1]
                dependency_start = observation.signal_session
            else:
                endpoint = dates[int(label.horizon) - 1]
                dependency_start = entry_day
            label_manifest = {
                **manifest,
                "bars": [
                    b
                    for b in manifest["bars"]
                    if dependency_start.isoformat() <= b["session"] <= endpoint.isoformat()
                ],
                "benchmark_bars": [
                    b
                    for b in manifest["benchmark_bars"]
                    if entry_day.isoformat() <= b["session"] <= endpoint.isoformat()
                ],
                "sessions": [d.isoformat() for d in dates if d <= endpoint],
                "adjustment_dependency_interval": [
                    dependency_start.isoformat(),
                    endpoint.isoformat(),
                ],
                "adjustment_vintage": "cached_current_values_unverified_historical_vintage",
            }
            row, added = save_label(
                session, episode, observation.id, label, policy, label_manifest, now
            )
            counts["persisted" if added else "reused"] += 1
            counts["selected_outcome_ids"].append(row.id)
    return counts
