"""Price/time/IV sensitivities, never probabilities or invented expected value."""

from datetime import datetime, time, timedelta
from decimal import Decimal

from traderadar.market.calendar import MarketCalendar, NYSECalendar
from traderadar.options.contracts import NY, OptionContract, OptionQuote, ScenarioResult
from traderadar.options.pricing import PricingInputs, price


def scenario_table(
    assessment_id: str,
    contract: OptionContract,
    quote: OptionQuote,
    asof: datetime,
    spots: list[Decimal],
    iv: float | None,
    inputs: PricingInputs,
    *,
    quantity: int = 1,
    fees: Decimal = Decimal(0),
    slippage: Decimal = Decimal(0),
    calendar: MarketCalendar | None = None,
) -> list[ScenarioResult]:
    if quantity <= 0 or fees < 0 or slippage < 0:
        raise ValueError("invalid scenario costs")
    calendar = calendar or NYSECalendar()
    sessions = calendar.sessions(asof.date() + timedelta(days=1), asof.date() + timedelta(days=80))
    result = []
    expiry = datetime.combine(contract.expiration, time(16), NY)
    for horizon in (5, 10, 20, "EXPIRY"):
        at = (
            expiry
            if horizon == "EXPIRY"
            else datetime.combine(sessions[int(horizon) - 1], time(16), NY)
        )
        expired = at >= expiry
        at = min(at, expiry)
        for spot in spots:
            for vol in [None] if iv is None else [iv * 0.8, iv, iv * 1.2]:
                value = price(
                    contract,
                    spot,
                    max(0, (expiry - at).total_seconds() / (365 * 86400)),
                    vol,
                    inputs,
                )
                gross = cost = net = None
                if value is not None and quote.bid is not None and quote.ask is not None:
                    mid = (quote.bid + quote.ask) / 2
                    gross = (value - mid) * contract.multiplier * quantity
                    # Expiry has no exit spread; otherwise assume the frozen observed spread.
                    cost = (
                        ((quote.ask - quote.bid) / 2 * (1 if expired else 2) + slippage)
                        * contract.multiplier
                        * quantity
                    )
                    net = gross - cost - fees
                basis = (
                    None if quote.ask is None else quote.ask * contract.multiplier * quantity + fees
                )
                result.append(
                    ScenarioResult(
                        assessment_id=assessment_id,
                        horizon="EXPIRY" if horizon == "EXPIRY" else f"SESSION_{horizon}",
                        valuation_at=at,
                        spot=spot,
                        iv_assumption=vol,
                        pricing_inputs_id=inputs.version,
                        gross_pnl=gross,
                        execution_cost=cost,
                        fees=fees if net is not None else None,
                        net_pnl=net,
                        return_on_debit_or_max_risk=net / basis
                        if net is not None and basis
                        else None,
                        valuation_status=(
                            "EXPIRED_AT_HORIZON" if expired and horizon != "EXPIRY" else "VALUED"
                        )
                        if net is not None
                        else "UNKNOWN_INPUTS",
                    )
                )
    return result


def pcs_scenario_table(
    assessment_id: str,
    short: OptionContract,
    long: OptionContract,
    short_quote: OptionQuote,
    long_quote: OptionQuote,
    asof: datetime,
    spots: list[Decimal],
    short_iv: float | None,
    long_iv: float | None,
    inputs: PricingInputs,
    *,
    quantity: int = 1,
    fees: Decimal = Decimal(0),
    calendar: MarketCalendar | None = None,
) -> list[ScenarioResult]:
    """Matched put vertical sensitivities; physical expiry remains theoretical payoff."""
    from traderadar.options.spreads import pcs_max_loss

    if short_quote.bid is None or long_quote.ask is None:
        raise ValueError("PCS entry requires short bid and long ask")
    credit = short_quote.bid - long_quote.ask
    basis = pcs_max_loss(short, long, credit, quantity, fees)
    if abs((short_quote.source_as_of - long_quote.source_as_of).total_seconds()) > 30:
        raise ValueError("ASYNCHRONOUS_LEG_QUOTES")
    if short_iv is None or long_iv is None:
        short_iv = long_iv = None
    short_rows = scenario_table(
        assessment_id,
        short,
        short_quote,
        asof,
        spots,
        short_iv,
        inputs,
        quantity=quantity,
        calendar=calendar,
    )
    long_rows = scenario_table(
        assessment_id,
        long,
        long_quote,
        asof,
        spots,
        long_iv,
        inputs,
        quantity=quantity,
        calendar=calendar,
    )
    results = []
    for s, long_result in zip(short_rows, long_rows, strict=True):
        gross = (
            None
            if s.gross_pnl is None or long_result.gross_pnl is None
            else long_result.gross_pnl - s.gross_pnl
        )
        cost = (
            None
            if s.execution_cost is None or long_result.execution_cost is None
            else s.execution_cost + long_result.execution_cost
        )
        net = None if gross is None or cost is None else gross - cost - fees
        results.append(
            long_result.model_copy(
                update=dict(
                    gross_pnl=gross,
                    execution_cost=cost,
                    fees=fees,
                    net_pnl=net,
                    return_on_debit_or_max_risk=net / basis if net is not None and basis else None,
                    valuation_status="THEORETICAL_EXPIRY_ASSIGNMENT_UNASSESSED"
                    if long_result.horizon == "EXPIRY"
                    or long_result.valuation_status == "EXPIRED_AT_HORIZON"
                    else long_result.valuation_status,
                )
            )
        )
    return results
