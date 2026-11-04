"""Offline orchestration through repositories; pricing functions perform no I/O."""

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from traderadar.options.contracts import (
    ContractAssessment,
    EventObservation,
    Leg,
    OptionAnalytics,
    PricingInputRecord,
)
from traderadar.options.events import event_risk
from traderadar.options.imports import import_file
from traderadar.options.liquidity import assess_liquidity
from traderadar.options.pricing import PricingInputs
from traderadar.options.repository import OptionsRepository
from traderadar.options.scenarios import pcs_scenario_table, scenario_table


class OptionsService:
    def __init__(self, session: Session, artifact_root: Path = Path(".traderadar/options/imports")):
        self.session = session
        self.repository = OptionsRepository(session)
        self.artifact_root = artifact_root

    def import_file(self, path: Path, *, allow_partial: bool = False) -> dict[str, Any]:
        return import_file(self.session, path, self.artifact_root, allow_partial=allow_partial)

    def assess(
        self,
        candidate_id: str,
        asof: datetime,
        *,
        thesis_id: str | None = None,
        legs: list[Leg] | None = None,
        spots: list[Decimal] | None = None,
        pricing_inputs: PricingInputs | None = None,
        hold_sessions: int = 10,
    ) -> dict[str, Any]:
        if asof.tzinfo is None:
            raise ValueError("aware asof required")
        missing = []
        quote_ids = []
        reasons: list[str] = []
        events: list[EventObservation] = []
        chosen = []
        from traderadar.options.thesis import resolve_thesis

        verified_thesis = None
        immutable_observation_id = candidate_id
        try:
            observation, verified_thesis, frozen = resolve_thesis(
                self.session, candidate_id, thesis_id, asof
            )
            self.repository.append("frozen_thesis", frozen, thesis_id)
            immutable_observation_id = str(observation.id)
            if spots is None:
                target_spots = []
                if verified_thesis.invalidation_price is not None:
                    target_spots.append(Decimal(str(verified_thesis.invalidation_price)))
                if verified_thesis.signal_spot is not None:
                    target_spots.append(Decimal(str(verified_thesis.signal_spot)))
                if verified_thesis.selected_target is not None:
                    target_spots.append(Decimal(str(verified_thesis.selected_target.price)))
                if target_spots:
                    spots = list(dict.fromkeys(target_spots))
        except ValueError as exc:
            missing.append(str(exc))
        if not legs:
            missing.append("EXACT_CONTRACT_LEGS")
        for leg in legs or []:
            contract = self.repository.contract(leg.contract_id)
            if verified_thesis is not None and contract.security_id != verified_thesis.security_id:
                missing.append("THESIS_CONTRACT_SECURITY_MISMATCH")
            quotes = [q for q in self.repository.quotes(contract.id) if q.known_at <= asof]
            if not quotes:
                missing.append("QUOTE:" + contract.id)
                continue
            quote = quotes[-1]
            quote_ids.append(quote.id)
            chosen.append((contract, quote))
            reasons.extend(assess_liquidity(quote, asof, abs(leg.signed_quantity)).reasons)
            if not contract.standard_deliverable or contract.adjustment_version != "STANDARD":
                missing.append("UNSUPPORTED_DELIVERABLE")
            if contract.expiration < asof.date():
                missing.append("CONTRACT_EXPIRED")
            events.extend(
                EventObservation.model_validate(x)
                for x in self.repository.records("event", str(contract.security_id))
            )
        _, event_reasons = event_risk(
            events, asof, (asof + timedelta(days=hold_sessions * 2)).date()
        )
        missing.extend(event_reasons)
        if not pricing_inputs:
            missing.append("RATE_DIVIDEND_PRICING_INPUTS")
        is_pcs = False
        if len(chosen) == 2 and legs:
            from traderadar.options.spreads import pcs_max_loss

            ordered = sorted(
                zip(legs, chosen, strict=True), key=lambda item: item[0].signed_quantity
            )
            short_leg, (short, short_quote) = ordered[0]
            long_leg, (long, long_quote) = ordered[1]
            try:
                if (
                    short_leg.signed_quantity != -long_leg.signed_quantity
                    or short_leg.signed_quantity >= 0
                ):
                    raise ValueError("PCS_QUANTITY_MISMATCH")
                if short_quote.bid is None or long_quote.ask is None:
                    raise ValueError("PCS_MISSING_ENTRY_SIDE")
                pcs_max_loss(
                    short, long, short_quote.bid - long_quote.ask, long_leg.signed_quantity
                )
                if abs((short_quote.source_as_of - long_quote.source_as_of).total_seconds()) > 30:
                    raise ValueError("ASYNCHRONOUS_LEG_QUOTES")
                is_pcs = True
            except ValueError as exc:
                missing.append(str(exc))
        elif len(legs or []) != 1 or (legs and legs[0].signed_quantity <= 0):
            missing.append("UNSUPPORTED_LEG_CONFIGURATION")
        assessment = ContractAssessment(
            candidate_observation_id=immutable_observation_id,
            thesis_id=thesis_id or "UNKNOWN",
            leg_ids=tuple(legs or []),
            quote_ids=tuple(quote_ids),
            assessed_at=asof,
            liquidity_status="READY" if chosen and not reasons else "UNASSESSABLE",
            economics_status="UNASSESSED",
            missing_inputs=tuple(dict.fromkeys(missing)),
            event_ids=tuple(e.id for e in events if e.known_at <= asof),
            warnings=tuple(reasons),
            policy_versions={"liquidity": "provisional-research-v1", "events": "conservative-v1"},
        )
        scenarios = []
        if len(chosen) == 1 and legs and legs[0].signed_quantity > 0:
            contract, quote = chosen[0]
            analytics = [
                OptionAnalytics.model_validate(x)
                for x in self.repository.records("analytics", quote.id)
            ]
            iv = analytics[-1].iv if analytics else None
            if spots is None and quote.underlying_price is not None:
                spots = [
                    quote.underlying_price * f for f in (Decimal(".9"), Decimal(1), Decimal("1.1"))
                ]
            if spots:
                scenarios = scenario_table(
                    assessment.id,
                    contract,
                    quote,
                    asof,
                    spots,
                    iv,
                    pricing_inputs or PricingInputs(),
                    quantity=legs[0].signed_quantity,
                )
        if is_pcs:
            if spots is None and short_quote.underlying_price is not None:
                spots = [
                    short_quote.underlying_price * f
                    for f in (Decimal(".9"), Decimal(1), Decimal("1.1"))
                ]
            if spots:

                def observed_iv(quote_id: str) -> float | None:
                    rows = self.repository.records("analytics", quote_id)
                    return OptionAnalytics.model_validate(rows[-1]).iv if rows else None

                scenarios = pcs_scenario_table(
                    assessment.id,
                    short,
                    long,
                    short_quote,
                    long_quote,
                    asof,
                    spots,
                    observed_iv(short_quote.id),
                    observed_iv(long_quote.id),
                    pricing_inputs or PricingInputs(),
                    quantity=long_leg.signed_quantity,
                )
        inputs = pricing_inputs or PricingInputs()
        provenance = PricingInputRecord(
            rate=inputs.rate,
            dividend_yield=inputs.dividend_yield,
            dividend_schedule_known=inputs.dividend_schedule_known,
            discrete_cash_dividends=inputs.discrete_cash_dividends,
            steps=inputs.steps,
            model_version=inputs.version,
        )
        self.repository.append("pricing_inputs", provenance, assessment.id)
        scenarios = [
            row.model_copy(update={"pricing_inputs_id": provenance.id}) for row in scenarios
        ]
        assessment = assessment.model_copy(
            update=dict(
                scenario_ids=tuple(s.id for s in scenarios),
                economics_status="SENSITIVITY_ONLY"
                if scenarios and all(s.net_pnl is not None for s in scenarios)
                else "UNASSESSABLE",
            )
        )
        self.repository.append("assessment", assessment, candidate_id)
        for scenario in scenarios:
            self.repository.append("scenario", scenario, assessment.id)
        return assessment.model_dump(mode="json")

    def scenarios(self, assessment_id: str) -> list[dict[str, Any]]:
        return self.repository.records("scenario", assessment_id)
