"""Exact standard call/put vertical expiry risk accounting."""

from decimal import Decimal

from traderadar.options.contracts import OptionContract


def long_call_max_loss(
    debit: Decimal, multiplier: Decimal, quantity: int, fees: Decimal = Decimal(0)
) -> Decimal:
    if debit < 0 or multiplier <= 0 or quantity <= 0 or fees < 0:
        raise ValueError("invalid cost")
    return debit * multiplier * quantity + fees


def pcs_max_loss(
    short: OptionContract,
    long: OptionContract,
    credit: Decimal,
    quantity: int = 1,
    fees: Decimal = Decimal(0),
) -> Decimal:
    if (
        short.right != "PUT"
        or long.right != "PUT"
        or short.strike <= long.strike
        or any(
            getattr(short, k) != getattr(long, k)
            for k in (
                "security_id",
                "expiration",
                "multiplier",
                "deliverable_id",
                "currency",
                "adjustment_version",
            )
        )
        or not short.standard_deliverable
        or not long.standard_deliverable
        or quantity <= 0
        or credit < 0
        or fees < 0
    ):
        raise ValueError("not matched standard PCS")
    width = short.strike - long.strike
    if credit > width:
        raise ValueError("credit exceeds width")
    return (width - credit) * short.multiplier * quantity + fees
