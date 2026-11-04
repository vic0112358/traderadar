"""Offline next-session paper fills and independent exit/expiry histories."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.market.calendar import MarketCalendar, NYSECalendar
from traderadar.options.contracts import (
    NY,
    ContractAssessment,
    OptionAnalytics,
    OptionQuote,
    Record,
)
from traderadar.options.liquidity import assess_liquidity
from traderadar.options.pricing import payoff
from traderadar.options.repository import OptionsRepository
from traderadar.paper.contracts import PaperFill, PaperMark, PaperOutcome, PaperRecommendation
from traderadar.paper.models import ActualFillRecord, PaperRecord


class LongitudinalMark(PaperMark):
    analytics_status: str = "UNKNOWN"
    analytics: dict[str, Any] | None = None


class PaperService:
    def __init__(
        self,
        session: Session,
        *,
        calendar: MarketCalendar | None = None,
        fee_per_contract: Decimal = Decimal(0),
    ):
        self.session = session
        self.options = OptionsRepository(session)
        self.calendar = calendar or NYSECalendar()
        self.fee = fee_per_contract
        if self.fee < 0:
            raise ValueError("negative fees")

    def _rows(self, kind: str, recommendation_id: str | None = None) -> list[dict[str, Any]]:
        stmt = select(PaperRecord).where(PaperRecord.kind == kind)
        if recommendation_id:
            stmt = stmt.where(PaperRecord.recommendation_id == recommendation_id)
        return [r.payload_json for r in self.session.scalars(stmt)]

    def _append(
        self, kind: str, key: str, record: Record, recid: str | None = None
    ) -> dict[str, Any]:
        old = self.session.scalar(
            select(PaperRecord).where(PaperRecord.kind == kind, PaperRecord.dedupe_key == key)
        )
        if old:
            return old.payload_json
        payload = record.model_dump(mode="json")
        self.session.add(
            PaperRecord(
                id=record.id,
                kind=kind,
                dedupe_key=key,
                recommendation_id=recid,
                payload_json=payload,
            )
        )
        self.session.flush()
        return payload

    def recommend(
        self,
        assessment_id: str,
        recommended_at: datetime,
        *,
        recommendation_id: str | None = None,
        target: Decimal | None = None,
        invalidation: Decimal | None = None,
        time_stop: date | None = None,
    ) -> dict[str, Any]:
        matches = [x for x in self.options.records("assessment") if x["id"] == assessment_id]
        if not matches:
            raise ValueError("unknown assessment")
        a = ContractAssessment.model_validate(matches[0])
        from traderadar.db.models import StrategyObservation
        from traderadar.options.thesis import resolve_thesis

        try:
            observation = self.session.get(StrategyObservation, int(a.candidate_observation_id))
        except ValueError as exc:
            raise ValueError("UNVERIFIED_THESIS_REFERENCE") from exc
        if observation is None:
            raise ValueError("UNVERIFIED_THESIS_REFERENCE")
        _, thesis, _ = resolve_thesis(
            self.session, observation.candidate_id, a.thesis_id, recommended_at
        )
        if any(
            self.options.contract(leg.contract_id).security_id != thesis.security_id
            for leg in a.leg_ids
        ):
            raise ValueError("THESIS_CONTRACT_SECURITY_MISMATCH")
        if recommended_at < a.assessed_at:
            raise ValueError("recommendation precedes assessment")
        if (
            a.missing_inputs
            or a.economics_status != "SENSITIVITY_ONLY"
            or a.liquidity_status != "READY"
        ):
            raise ValueError("assessment unready: " + ",".join(a.missing_inputs))
        rec = PaperRecommendation(
            id=recommendation_id or str(uuid4()),
            assessment_id=assessment_id,
            recommended_at=recommended_at,
            legs=a.leg_ids,
            target=target,
            invalidation=invalidation,
            time_stop=time_stop,
        )
        return self._append("recommendation", assessment_id, rec, rec.id)

    def recommendations(self) -> list[dict[str, Any]]:
        result = []
        for r in self._rows("recommendation"):
            updates = self._rows("state", r["id"])
            result.append(
                dict(
                    r,
                    status=max(updates, key=lambda u: u["effective_at"])["status"]
                    if updates
                    else r["status"],
                )
            )
        return result

    def outcomes(self, recommendation_id: str) -> list[dict[str, Any]]:
        return self._rows("outcome", recommendation_id)

    def mark(self, asof: datetime) -> dict[str, Any]:
        if asof.tzinfo is None:
            raise ValueError("aware asof required")
        asof = asof.astimezone(NY)
        for payload in self._rows("recommendation"):
            rec = PaperRecommendation.model_validate(payload)
            if rec.recommended_at > asof:
                continue
            if len(rec.legs) == 2:
                self._mark_pcs(rec, asof)
                continue
            if len(rec.legs) != 1:
                continue  # Unsupported combinations never get reconstructed prices.
            leg = rec.legs[0]
            contract = self.options.contract(leg.contract_id)
            quotes = [q for q in self.options.quotes(contract.id) if q.known_at <= asof]
            sessions = self.calendar.sessions(
                rec.recommended_at.date() + timedelta(days=1),
                rec.recommended_at.date() + timedelta(days=20),
            )
            window = sessions[: rec.entry_window_sessions]
            fills = self._rows("fill", rec.id)
            if not fills:
                eligible = [
                    q
                    for q in quotes
                    if q.source_as_of.date() in window
                    and q.source_as_of > rec.recommended_at
                    and q.known_at.date() == q.source_as_of.date()
                    and assess_liquidity(q, q.known_at, abs(leg.signed_quantity)).entry_ready
                ]
                if eligible:
                    q = min(
                        eligible, key=lambda observed: (observed.known_at, observed.source_as_of)
                    )
                    value = q.ask if leg.signed_quantity > 0 else q.bid
                    fill = PaperFill(
                        recommendation_id=rec.id,
                        contract_id=contract.id,
                        observation_ids=(q.id,),
                        effective_at=q.source_as_of,
                        known_at=q.known_at,
                        price=value,
                        fees=self.fee * abs(leg.signed_quantity),
                        quantity=leg.signed_quantity,
                    )
                    fills = [self._append("fill", rec.id, fill, rec.id)]
                    self._state(rec, "HYPOTHETICALLY_FILLED", q.known_at)
                else:
                    self._state(
                        rec,
                        "UNASSESSABLE" if window and asof.date() > window[-1] else "WAITING_QUOTE",
                        asof,
                    )
                    continue
            fill = PaperFill.model_validate(fills[0])
            qty = abs(fill.quantity)
            after = [
                q
                for q in quotes
                if q.source_as_of > fill.effective_at and q.known_at >= fill.known_at
            ]
            self._daily_marks(rec, fill, quotes, contract.expiration, asof)
            completed = {
                x["track"] for x in self.outcomes(rec.id) if x["completeness"] == "COMPLETE"
            }
            # Explicit known quote triggers; daily OHLC cannot invent intraday ordering.
            if "RECOMMENDED_EXIT" not in completed:
                pending_trigger: str | None = None
                trigger_known: datetime | None = None
                for q in sorted(
                    after, key=lambda observed: (observed.known_at, observed.source_as_of)
                ):
                    if not assess_liquidity(q, q.known_at, qty).entry_ready:
                        continue
                    if (
                        pending_trigger is not None
                        and trigger_known is not None
                        and q.source_as_of > trigger_known
                    ):
                        value = q.bid if fill.quantity > 0 else q.ask
                        self._outcome(
                            rec,
                            fill,
                            "RECOMMENDED_EXIT",
                            pending_trigger,
                            value,
                            q.source_as_of,
                            q.known_at,
                            (q.id,),
                        )
                        self._state(rec, "CLOSED", q.known_at)
                        break
                    trigger = None
                    if q.underlying_price is not None:
                        if rec.invalidation is not None and q.underlying_price <= rec.invalidation:
                            trigger = "INVALIDATION"
                        elif rec.target is not None and q.underlying_price >= rec.target:
                            trigger = "TARGET"
                    if trigger is None and rec.time_stop and q.source_as_of.date() >= rec.time_stop:
                        trigger = "TIME_STOP"
                    if trigger and pending_trigger is None:
                        pending_trigger = trigger
                        trigger_known = q.known_at
            expiry = datetime.combine(contract.expiration, time(16), NY)
            if expiry <= asof:
                settlement = [
                    q for q in quotes if q.source_as_of == expiry and q.underlying_asof == expiry
                ]
                expiry_quote = settlement[-1] if settlement else None
                value = (
                    payoff(contract, expiry_quote.underlying_price)
                    if expiry_quote and expiry_quote.underlying_price is not None
                    else None
                )
                for track in ("RECOMMENDED_EXIT", "HOLD_TO_EXPIRY"):
                    if track not in {
                        x["track"] for x in self.outcomes(rec.id) if x["completeness"] == "COMPLETE"
                    }:
                        self._outcome(
                            rec,
                            fill,
                            track,
                            "EXPIRY",
                            value,
                            expiry,
                            asof,
                            (expiry_quote.id,) if expiry_quote else (),
                        )
                self._state(rec, "EXPIRED" if value is not None else "UNASSESSABLE", asof)
        return dict(
            asof=asof.astimezone(NY).isoformat(),
            recommendations=self.recommendations(),
            coverage="IMPORTED_QUOTES_ONLY",
            bias=["UNFILLED_AND_MISSING_EXITS_RETAINED"],
        )

    def _daily_marks(
        self,
        rec: PaperRecommendation,
        fill: PaperFill,
        quotes: list[OptionQuote],
        expiration: date,
        asof: datetime,
    ) -> None:
        # The entry window limits fills only: holdings retain every session to expiry.
        days = self.calendar.sessions(fill.effective_at.date(), min(expiration, asof.date()))
        existing = {(row["contract_id"], row["effective_at"]) for row in self._rows("mark", rec.id)}
        analytics = self.options.records("analytics")
        for day in days:
            close = datetime.combine(day, time(16), NY)
            if hasattr(self.calendar, "calendar"):
                close = (
                    self.calendar.calendar.session_close(str(day)).to_pydatetime().astimezone(NY)
                )
            if close > asof or close < fill.effective_at:
                continue
            if (fill.contract_id, close.isoformat()) in existing:
                continue
            candidates = [
                q
                for q in quotes
                if q.known_at <= asof
                and q.source_as_of >= fill.effective_at
                and timedelta(0) <= close - q.source_as_of <= timedelta(minutes=15)
            ]
            q = (
                max(candidates, key=lambda x: (x.source_as_of, x.known_at, x.id))
                if candidates
                else None
            )
            evidence = [
                OptionAnalytics.model_validate(a)
                for a in analytics
                if q is not None
                and a.get("quote_id") == q.id
                and datetime.fromisoformat(a["created_at"]) <= asof
            ]
            a = max(evidence, key=lambda x: (x.created_at, x.id)) if evidence else None
            price = (q.bid if fill.quantity > 0 else q.ask) if q else None
            reasons: tuple[str, ...] = () if price is not None else ("MISSING_CLOSE_QUOTE",)
            if a is None:
                reasons += ("ANALYTICS_UNKNOWN",)
            self._append(
                "mark",
                f"{rec.id}:{fill.contract_id}:{day}",
                LongitudinalMark(
                    recommendation_id=rec.id,
                    contract_id=fill.contract_id,
                    observation_ids=(q.id,) if q else (),
                    effective_at=close,
                    known_at=asof,
                    price=price,
                    reason_codes=reasons,
                    analytics_status="OBSERVED" if a else "UNKNOWN",
                    analytics=dict(
                        a.model_dump(mode="json"),
                        availability_basis="created_at",
                        units={
                            "iv": "annualized-decimal",
                            "delta": "share/share",
                            "gamma": "delta/currency",
                            "theta": a.theta_unit,
                            "vega": a.vega_unit,
                        },
                    )
                    if a
                    else None,
                ),
                rec.id,
            )

    def _state(self, rec: PaperRecommendation, status: str, at: datetime) -> None:
        from traderadar.options.contracts import Record

        class State(Record):
            status: str
            effective_at: datetime

        self._append(
            "state",
            f"{rec.id}:{status}:{at.isoformat()}",
            State(status=status, effective_at=at),
            rec.id,
        )

    def _outcome(
        self,
        rec: PaperRecommendation,
        fill: PaperFill,
        track: Any,
        reason: str,
        value: Decimal | None,
        at: datetime,
        known: datetime,
        ids: tuple[str, ...],
    ) -> dict[str, Any]:
        contract = self.options.contract(fill.contract_id)
        gross = (
            None
            if value is None or fill.price is None
            else (value - fill.price) * contract.multiplier * fill.quantity
        )
        fees = (fill.fees or Decimal(0)) + (
            self.fee * abs(fill.quantity) if reason != "EXPIRY" else Decimal(0)
        )
        outcome = PaperOutcome(
            recommendation_id=rec.id,
            observation_ids=ids,
            effective_at=at,
            known_at=known,
            track=track,
            exit_reason=reason,
            gross_pnl=gross,
            net_pnl=None if gross is None else gross - fees,
            max_risk_basis=None
            if fill.price is None
            else abs(fill.price * contract.multiplier * fill.quantity) + fees,
            completeness="COMPLETE" if gross is not None else "UNASSESSABLE",
            reason_codes=("THEORETICAL_INTRINSIC_ONLY", "PHYSICAL_ASSIGNMENT_UNRESOLVED")
            if reason == "EXPIRY" and contract.settlement == "PHYSICAL" and gross is not None
            else (() if gross is not None else ("SETTLEMENT_UNKNOWN",)),
        )
        return self._append(
            "outcome",
            f"{rec.id}:{track}:{reason}:{'known' if value is not None else 'unknown'}",
            outcome,
            rec.id,
        )

    def import_actual_fill(
        self, identity: str, contract_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self.options.contract(contract_id)
        if self.session.get(ActualFillRecord, identity):
            raise ValueError("actual fill already imported")
        self.session.add(
            ActualFillRecord(id=identity, contract_id=contract_id, payload_json=payload)
        )
        self.session.flush()
        return dict(id=identity, contract_id=contract_id, record_type="USER_ACTUAL_FILL")

    def _mark_pcs(self, rec: PaperRecommendation, asof: datetime) -> None:
        """Matched PCS: synchronous sized observations, side prices, separate assignment risk."""
        from traderadar.options.spreads import pcs_max_loss

        ordered = sorted(rec.legs, key=lambda leg: leg.signed_quantity)
        short_leg, long_leg = ordered
        short = self.options.contract(short_leg.contract_id)
        long = self.options.contract(long_leg.contract_id)
        if short_leg.signed_quantity != -long_leg.signed_quantity:
            self._state(rec, "UNASSESSABLE", asof)
            return
        qty = long_leg.signed_quantity
        short_quotes = [q for q in self.options.quotes(short.id) if q.known_at <= asof]
        long_quotes = [q for q in self.options.quotes(long.id) if q.known_at <= asof]
        bundles = []
        for sq in short_quotes:
            for lq in long_quotes:
                known = max(sq.known_at, lq.known_at)
                if abs((sq.source_as_of - lq.source_as_of).total_seconds()) > 30:
                    continue
                if not all(assess_liquidity(q, known, qty).entry_ready for q in (sq, lq)):
                    continue
                bundles.append((known, sq, lq))
        bundles.sort(key=lambda row: (row[0], max(row[1].source_as_of, row[2].source_as_of)))
        fills = self._rows("fill", rec.id)
        if not fills:
            sessions = self.calendar.sessions(
                rec.recommended_at.date() + timedelta(days=1),
                rec.recommended_at.date() + timedelta(days=20),
            )[: rec.entry_window_sessions]
            eligible = [
                b
                for b in bundles
                if all(
                    q.source_as_of.date() in sessions
                    and q.known_at.date() == q.source_as_of.date()
                    and q.source_as_of > rec.recommended_at
                    for q in b[1:]
                )
            ]
            if not eligible:
                self._state(
                    rec,
                    "UNASSESSABLE" if sessions and asof.date() > sessions[-1] else "WAITING_QUOTE",
                    asof,
                )
                return
            known, sq, lq = eligible[0]
            assert sq.bid is not None and lq.ask is not None
            try:
                pcs_max_loss(short, long, sq.bid - lq.ask, qty, self.fee * qty * 2)
            except ValueError:
                self._state(rec, "UNASSESSABLE", known)
                return
            with self.session.begin_nested():
                for leg, q, value in ((short_leg, sq, sq.bid), (long_leg, lq, lq.ask)):
                    fill = PaperFill(
                        recommendation_id=rec.id,
                        contract_id=leg.contract_id,
                        observation_ids=(q.id,),
                        effective_at=max(sq.source_as_of, lq.source_as_of),
                        known_at=known,
                        price=value,
                        fees=self.fee * qty,
                        quantity=leg.signed_quantity,
                    )
                    self._append("fill", rec.id + ":" + leg.contract_id, fill, rec.id)
            fills = self._rows("fill", rec.id)
            self._state(rec, "HYPOTHETICALLY_FILLED", known)
        by_contract = {f["contract_id"]: PaperFill.model_validate(f) for f in fills}
        sf = by_contract[short.id]
        lf = by_contract[long.id]
        assert sf.price is not None and lf.price is not None
        for contract, fill in ((short, sf), (long, lf)):
            self._daily_marks(
                rec, fill, self.options.quotes(contract.id), contract.expiration, asof
            )
        credit = sf.price - lf.price
        basis = pcs_max_loss(short, long, credit, qty, self.fee * qty * 4)
        after = [
            b
            for b in bundles
            if min(b[1].source_as_of, b[2].source_as_of) > sf.effective_at and b[0] >= sf.known_at
        ]
        complete = {o["track"] for o in self.outcomes(rec.id) if o["completeness"] == "COMPLETE"}
        if "RECOMMENDED_EXIT" not in complete:
            pending = None
            trigger_known = None
            for known, sq, lq in after:
                if (
                    pending is not None
                    and trigger_known is not None
                    and min(sq.source_as_of, lq.source_as_of) > trigger_known
                ):
                    assert sq.ask is not None and lq.bid is not None
                    debit = sq.ask - lq.bid
                    gross = (credit - debit) * short.multiplier * qty
                    outcome = PaperOutcome(
                        recommendation_id=rec.id,
                        observation_ids=(sq.id, lq.id),
                        effective_at=max(sq.source_as_of, lq.source_as_of),
                        known_at=known,
                        track="RECOMMENDED_EXIT",
                        exit_reason=pending,
                        gross_pnl=gross,
                        net_pnl=gross - self.fee * qty * 4,
                        max_risk_basis=basis,
                        completeness="COMPLETE",
                        reason_codes=("LEG_EXECUTION_AND_EARLY_ASSIGNMENT_RISK",),
                    )
                    self._append("outcome", rec.id + ":RECOMMENDED_EXIT", outcome, rec.id)
                    self._state(rec, "CLOSED", known)
                    break
                if pending is not None:
                    continue
                spot = sq.underlying_price
                if spot is not None and rec.invalidation is not None and spot <= rec.invalidation:
                    pending = "INVALIDATION"
                elif spot is not None and rec.target is not None and spot >= rec.target:
                    pending = "TARGET"
                elif rec.time_stop and sq.source_as_of.date() >= rec.time_stop:
                    pending = "TIME_STOP"
                if pending is not None and trigger_known is None:
                    trigger_known = known
        expiry = datetime.combine(short.expiration, time(16), NY)
        if expiry <= asof:
            # Physical exercise, pin risk and early assignment cannot be inferred from stock OHLC.
            # Keep independent expiry track unknown even if recommended exit was observed.
            for track in ("RECOMMENDED_EXIT", "HOLD_TO_EXPIRY"):
                if track in {
                    o["track"] for o in self.outcomes(rec.id) if o["completeness"] == "COMPLETE"
                }:
                    continue
                outcome = PaperOutcome(
                    recommendation_id=rec.id,
                    observation_ids=(),
                    effective_at=expiry,
                    known_at=asof,
                    track=track,
                    exit_reason="EXPIRY",
                    max_risk_basis=basis,
                    completeness="UNASSESSABLE",
                    reason_codes=("PHYSICAL_ASSIGNMENT_UNRESOLVED",),
                )
                self._append("outcome", rec.id + ":" + track + ":expiry", outcome, rec.id)
