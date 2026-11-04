"""Strict confirmed EQL → sweep/reclaim → BOS → exact-reference retest replay.

All identities are causal and prefix stable. Provisional sources are deliberately a separate
contract and cannot enter this confirmed-pivot calculator.
"""

from collections.abc import Sequence as BarSequence
from datetime import date, datetime
from typing import Any, Literal

from traderadar.features.contracts import FeatureBar
from traderadar.features.smc import Price, valid_prices
from traderadar.market.calendar import MarketCalendar

from .common import atrs, prefix, validate
from .contracts import (
    ActiveLevel,
    EqualPair,
    Pivot,
    Sequence,
    SequenceSnapshot,
    ShadowConfig,
    StructureEvent,
    fingerprint,
)


def replay_sequences(
    bars: BarSequence[FeatureBar],
    *,
    run_id: str,
    observation_id: int | str,
    security_id: int,
    decision_session: date,
    config: ShadowConfig | None = None,
    calendar: MarketCalendar | None = None,
    timeframe: Literal["1d", "1w"] = "1d",
    cutoff: datetime | None = None,
    reconstructed: bool = True,
) -> SequenceSnapshot:
    config = config or ShadowConfig()
    bars = prefix(bars, decision_session, cutoff=cutoff, reconstructed=reconstructed)
    problem = validate(bars, decision_session, calendar=calendar, timeframe=timeframe)
    basis = bars[-1].price_basis if bars else "UNKNOWN"
    base: dict[str, Any] = dict(
        run_id=run_id,
        observation_id=observation_id,
        security_id=security_id,
        decision_session=decision_session,
        price_basis=basis,
        timeframe=timeframe,
        input_fingerprint=fingerprint(bars),
        configuration_fingerprint=fingerprint(config),
        availability_cutoff=cutoff,
        reconstructed=reconstructed,
        input_observed_at=max((b.fetched_at for b in bars if b.fetched_at), default=None),
    )
    if problem:
        return SequenceSnapshot(**base, reasons=(problem,), diagnostics={"state": "UNKNOWN"})
    atr_values = atrs(bars)
    prices = valid_prices(list(bars))
    pivots: list[Pivot] = []
    pairs: list[EqualPair] = []
    levels: dict[str, ActiveLevel] = {}
    sequences: dict[str, Sequence] = {}
    events: list[StructureEvent] = []
    event_indices: dict[str, int] = {}
    broken: set[str] = set()
    bias = "UNKNOWN"
    rejections: dict[str, int] = {}
    pair_by_id: dict[str, EqualPair] = {}

    def reject(reason: str) -> None:
        rejections[reason] = rejections.get(reason, 0) + 1

    def identity(kind: str, *parts: Any) -> str:
        digest = fingerprint([security_id, timeframe, basis, fingerprint(config), *parts])
        return f"{kind}:{digest[:24]}"

    def add_event(
        kind: str,
        bar: Price,
        ids: tuple[str, ...],
        *,
        prior: str | None = None,
        penetration: float | None = None,
        reclaim: float | None = None,
    ) -> StructureEvent:
        eid = identity(kind, ids, bar.session_date)
        event = StructureEvent(
            event_id=eid,
            event_type=kind,
            direction="BULLISH",
            event_session=bar.session_date,
            known_at=bar.session_date,
            source_level_ids=ids,
            evidence_ohlc=(bar.open, bar.high, bar.low, bar.close),
            prior_bias=prior,
            penetration_atr=penetration,
            reclaim_atr=reclaim,
        )
        events.append(event)
        event_indices[eid] = i
        return event

    for i, bar in enumerate(prices):
        day, atr = bar.session_date, atr_values[i]
        # Update active lifecycle before consuming levels, without deleting audit records.
        for lid, level in list(levels.items()):
            known_index = next(
                j for j, b in enumerate(prices[: i + 1]) if b.session_date == level.known_at
            )
            origin_index = next(
                j for j, b in enumerate(prices[: i + 1]) if b.session_date == level.origin_session
            )
            oa, ka = i - origin_index, i - known_index
            updates: dict[str, Any] = {
                "origin_age_bars": oa,
                "known_age_bars": ka,
                "distance_atr": (bar.close - level.price) / atr
                if atr is not None and atr > 0
                else None,
                "relevant": abs(bar.close - level.price) / atr <= config.level_max_distance_atr
                if atr is not None and atr > 0
                else None,
            }
            if level.invalidated_at is None and level.retired_at is None:
                failed = (
                    bar.close > level.price
                    if level.source_type == "pivot_high"
                    else bar.close < level.price
                )
                if day > level.known_at and failed:
                    updates.update(invalidated_at=day, reasons=("OPPOSING_CLOSE",))
                elif oa > config.level_max_origin_age_bars or ka > config.level_max_known_age_bars:
                    updates.update(retired_at=day, reasons=("AGE_EXPIRED",))
                if bar.low <= level.price <= bar.high:
                    updates["last_touch"] = day
            levels[lid] = level.model_copy(update=updates)
        # Control-like break classification is causal and remains separate from sequence stage.
        crosses: dict[str, StructureEvent] = {}
        for p in pivots:
            if p.pivot_id in broken or p.known_at >= day or not i:
                continue
            crossing = (
                prices[i - 1].close <= p.price < bar.close
                if p.side == "high"
                else prices[i - 1].close >= p.price > bar.close
            )
            if crossing:
                direction = "BULLISH" if p.side == "high" else "BEARISH"
                kind = (
                    "INITIAL_BREAK"
                    if bias == "UNKNOWN"
                    else "BOS"
                    if bias == direction
                    else "CHOCH"
                )
                e = add_event(kind, bar, (p.pivot_id,), prior=bias)
                if direction == "BEARISH":
                    e = e.model_copy(update={"direction": direction})
                    events[-1] = e
                crosses[p.pivot_id] = e
                broken.add(p.pivot_id)
                bias = direction
        for sid, seq in list(sequences.items()):
            if seq.state in ("INVALIDATED", "EXPIRED", "UNKNOWN", "RETEST_CONFIRMED"):
                continue
            pair = pair_by_id[seq.eql_id]
            level = levels[seq.eql_id]
            stage_age = i - next(
                j for j, b in enumerate(prices[: i + 1]) if b.session_date == seq.state_known_at
            )
            ages = {**seq.stage_ages, seq.state: stage_age}
            seq = seq.model_copy(update={"stage_ages": ages})
            sequences[sid] = seq
            if day <= seq.state_known_at:
                continue
            # Invalidation uses frozen equality ATR and configured buffer, never today's ATR.
            failed_eql = (
                bar.close < level.price - config.invalidation_buffer_atr * pair.reference_atr
            )
            failed_zone = seq.zone is not None and bar.close < seq.zone[0]
            if failed_eql or failed_zone:
                sequences[sid] = seq.model_copy(
                    update={
                        "state": "INVALIDATED",
                        "state_known_at": day,
                        "invalidated_at": day,
                        "reasons": (
                            "EQL_CLOSE_INVALIDATION" if failed_eql else "RETEST_ZONE_INVALIDATION",
                        ),
                    }
                )
                continue
            limit = {
                "EQL_KNOWN": config.sequence_eql_to_sweep_max_bars,
                "SWEPT_RECLAIMED": config.sequence_sweep_to_break_max_bars,
                "BREAK_CONFIRMED": config.sequence_break_to_retest_max_bars,
            }[seq.state]
            if stage_age > limit or level.retired_at is not None:
                sequences[sid] = seq.model_copy(
                    update={
                        "state": "EXPIRED",
                        "state_known_at": day,
                        "reasons": ("STAGE_OR_LEVEL_EXPIRED",),
                    }
                )
                continue
            if atr is None or atr <= 0:
                sequences[sid] = seq.model_copy(
                    update={
                        "state": "UNKNOWN",
                        "state_known_at": day,
                        "reasons": ("ATR_UNAVAILABLE",),
                    }
                )
                continue
            if seq.state == "EQL_KNOWN":
                if (
                    level.invalidated_at is None
                    and bar.low < level.price <= bar.close
                    and level.relevant
                ):
                    e = add_event(
                        "SWEEP_RECLAIM",
                        bar,
                        (level.level_id,),
                        penetration=(level.price - bar.low) / atr,
                        reclaim=(bar.close - level.price) / atr,
                    )
                    eligible = [
                        p
                        for p in pivots
                        if p.side == "high"
                        and p.known_at < day
                        and p.price > bar.close
                        and i - p.origin_index <= config.level_max_origin_age_bars
                        and i - p.known_index <= config.level_max_known_age_bars
                        and levels[p.pivot_id].invalidated_at is None
                        and levels[p.pivot_id].retired_at is None
                    ]
                    ref = max(
                        eligible,
                        key=lambda p: (p.origin_session, p.known_at, p.pivot_id),
                        default=None,
                    )
                    sequences[sid] = seq.model_copy(
                        update={
                            "state": "SWEPT_RECLAIMED",
                            "state_known_at": day,
                            "sweep_id": e.event_id,
                            "reclaim_id": e.event_id,
                            "break_reference": ref,
                            "reasons": () if ref else ("BREAK_REFERENCE_UNKNOWN",),
                        }
                    )
            elif seq.state == "SWEPT_RECLAIMED" and seq.break_reference:
                ref = seq.break_reference
                event = crosses.get(ref.pivot_id)
                if event and event.event_type == "BOS" and event.direction == "BULLISH":
                    # Exact reference, frozen break ATR. Same bar cannot also be a retest.
                    zone = (
                        ref.price - config.retest_zone_atr * atr,
                        ref.price + config.retest_zone_atr * atr,
                    )
                    sequences[sid] = seq.model_copy(
                        update={
                            "state": "BREAK_CONFIRMED",
                            "state_known_at": day,
                            "break_id": event.event_id,
                            "zone": zone,
                            "reasons": (),
                        }
                    )
                elif event:
                    sequences[sid] = seq.model_copy(
                        update={"reasons": (f"{event.event_type}_NOT_BOS",)}
                    )
            elif (
                seq.state == "BREAK_CONFIRMED" and seq.zone and seq.break_reference and seq.break_id
            ):
                if (
                    bar.low <= seq.zone[1]
                    and bar.high >= seq.zone[0]
                    and bar.close >= seq.break_reference.price
                ):
                    e = add_event("RETEST", bar, (seq.break_reference.pivot_id, seq.break_id))
                    sequences[sid] = seq.model_copy(
                        update={
                            "state": "RETEST_CONFIRMED",
                            "state_known_at": day,
                            "retest_id": e.event_id,
                        }
                    )
        # Invalidate event evidence on a strictly later opposing close.
        for j, e in enumerate(events):
            if e.invalidated_at is not None or e.event_session >= day:
                continue
            source = levels.get(e.source_level_ids[0])
            if source and (
                (e.direction == "BULLISH" and bar.close < source.price)
                or (e.direction == "BEARISH" and bar.close > source.price)
            ):
                events[j] = e.model_copy(update={"invalidated_at": day})
        # Confirm strict pivots only after event evaluation at this close.
        origin = i - config.pivot_right
        if origin < config.pivot_left:
            continue
        window = prices[origin - config.pivot_left : origin] + prices[origin + 1 : i + 1]
        for side in ("high", "low"):
            price = getattr(prices[origin], side)
            strict = all(
                price > getattr(b, side) if side == "high" else price < getattr(b, side)
                for b in window
            )
            if not strict:
                continue
            pid = identity("pivot", side, prices[origin].session_date)
            p = Pivot(
                pivot_id=pid,
                side=side,
                price=price,
                origin_session=prices[origin].session_date,
                confirmed_session=day,
                known_at=day,
                left=config.pivot_left,
                right=config.pivot_right,
                origin_index=origin,
                known_index=i,
            )
            # A pivot already breached between origin and confirmation is not an active constituent.
            breached = any(
                b.close > price if side == "high" else b.close < price
                for b in prices[origin + 1 : i + 1]
            )
            levels[pid] = ActiveLevel(
                level_id=pid,
                source_ids=(pid,),
                source_type=f"pivot_{side}",
                price=price,
                known_at=day,
                active_since=day,
                origin_session=p.origin_session,
                invalidated_at=day if breached else None,
                reasons=("BREACHED_BEFORE_CONFIRMATION",) if breached else (),
            )
            if side == "low" and not breached:
                for older in pivots:
                    if older.side != "low":
                        continue
                    gap = origin - older.origin_index
                    prior_level = levels[older.pivot_id]
                    if gap > config.equal_pair_max_gap_bars:
                        reject("PAIR_GAP")
                        continue
                    if (
                        prior_level.invalidated_at is not None
                        or prior_level.retired_at is not None
                        or i - older.origin_index > config.level_max_origin_age_bars
                        or i - older.known_index > config.level_max_known_age_bars
                    ):
                        reject("INELIGIBLE_CONSTITUENT")
                        continue
                    if atr is None or atr <= 0:
                        reject("EQUALITY_ATR_UNAVAILABLE")
                        continue
                    diff = price - older.price
                    if abs(diff) > config.equal_tolerance_atr * atr + 1e-12:
                        reject("OUTSIDE_EQUAL_TOLERANCE")
                        continue
                    pair_id = identity("eql", older.pivot_id, pid)
                    pair = EqualPair(
                        pair_id=pair_id,
                        pivot_ids=(older.pivot_id, pid),
                        origin_sessions=(older.origin_session, p.origin_session),
                        known_sessions=(older.known_at, day),
                        formation_session=p.origin_session,
                        confirmation_session=day,
                        reference_atr=atr,
                        atr_session=day,
                        signed_difference=diff,
                        absolute_difference_atr=abs(diff) / atr,
                        tolerance_atr=config.equal_tolerance_atr,
                        pair_gap_bars=gap,
                    )
                    pairs.append(pair)
                    pair_by_id[pair_id] = pair
                    level_price = (price + older.price) / 2
                    levels[pair_id] = ActiveLevel(
                        level_id=pair_id,
                        source_ids=pair.pivot_ids,
                        source_type="EQL",
                        price=level_price,
                        known_at=day,
                        active_since=day,
                        origin_session=older.origin_session,
                    )
                    sid = identity("sequence", pair_id)
                    sequences[sid] = Sequence(
                        sequence_id=sid, eql_id=pair_id, state="EQL_KNOWN", state_known_at=day
                    )
            pivots.append(p)

    def selection(s: Sequence) -> tuple[Any, ...]:
        distance = levels[s.eql_id].distance_atr
        return (
            -s.state_known_at.toordinal(),
            abs(distance) if distance is not None else float("inf"),
            s.sequence_id,
        )

    selected = min(sequences.values(), key=selection, default=None)
    return SequenceSnapshot(
        **base,
        pivots=tuple(pivots),
        pairs=tuple(pairs),
        levels=tuple(levels.values()),
        events=tuple(events),
        sequences=tuple(sequences.values()),
        selected_sequence_id=selected.sequence_id if selected else None,
        diagnostics={
            "rejected_sources": rejections,
            "confirmed_only": True,
            "state_counts": {
                s: sum(x.state == s for x in sequences.values())
                for s in sorted({x.state for x in sequences.values()})
            },
            "baseline_score_effect": 0,
        },
    )
