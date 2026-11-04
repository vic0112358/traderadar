"""Pure quote readiness, independent of technical ranking."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from traderadar.options.contracts import OptionQuote


@dataclass(frozen=True)
class LiquidityPolicy:
    max_age_seconds: int = 60
    max_skew_seconds: int = 30
    max_feed_delay_seconds: int = 15
    max_absolute_width: Decimal = Decimal(".50")
    max_relative_width: Decimal = Decimal(".20")
    allow_locked: bool = False
    version: str = "provisional-research-v1"


@dataclass(frozen=True)
class LiquidityResult:
    status: str
    absolute_width: Decimal | None
    relative_width: Decimal | None
    mid: Decimal | None
    reasons: tuple[str, ...]
    entry_ready: bool


def assess_liquidity(
    quote: OptionQuote,
    asof: datetime,
    quantity: int = 1,
    policy: LiquidityPolicy = LiquidityPolicy(),
) -> LiquidityResult:
    if asof.tzinfo is None:
        raise ValueError("aware asof required")
    if quantity <= 0:
        raise ValueError("positive quantity required")
    reasons = []
    width = mid = relative = None
    if quote.bid is None or quote.ask is None:
        reasons.append("MISSING_SIDE")
    else:
        width = quote.ask - quote.bid
        mid = (quote.ask + quote.bid) / 2
        if mid > 0:
            relative = width / mid
        else:
            reasons.append("ZERO_MIDPOINT")
        if width == 0 and not policy.allow_locked:
            reasons.append("LOCKED_QUOTE")
        if quote.bid == 0:
            reasons.append("ZERO_BID")
        if width > policy.max_absolute_width:
            reasons.append("ABSOLUTE_SPREAD")
        if relative is not None and relative > policy.max_relative_width:
            reasons.append("RELATIVE_SPREAD")
    if quote.bid_size is None or quote.ask_size is None:
        reasons.append("SIZE_UNKNOWN")
    elif min(quote.bid_size, quote.ask_size) < quantity:
        reasons.append("INSUFFICIENT_SIZE")
    if quote.known_at > asof or quote.source_as_of > asof:
        reasons.append("NOT_YET_KNOWN")
    if quote.market_session == "CLOSED":
        reasons.append("CLOSED_SESSION_SNAPSHOT")
    elif quote.market_session != "OPEN":
        reasons.append(quote.market_session + "_SESSION")
    elif (asof - quote.source_as_of).total_seconds() > policy.max_age_seconds:
        reasons.append("STALE")
    if quote.underlying_asof is None:
        reasons.append("UNDERLYING_TIME_UNKNOWN")
    elif (
        abs((quote.source_as_of - quote.underlying_asof).total_seconds()) > policy.max_skew_seconds
    ):
        reasons.append("STALE_UNDERLYING_SKEW")
    if quote.feed_delay_seconds is None:
        reasons.append("FEED_DELAY_UNKNOWN")
    elif quote.feed_delay_seconds > policy.max_feed_delay_seconds:
        reasons.append("DELAYED_FEED")
    return LiquidityResult(
        "READY" if not reasons else "UNASSESSABLE",
        width,
        relative,
        mid,
        tuple(reasons),
        not reasons,
    )
