"""CRR American tree, ACT/365, explicit continuous dividend yield.
Discrete cash dividends remain unsupported rather than silently using European pricing.
"""

from dataclasses import dataclass
from decimal import Decimal
from math import exp, isfinite, sqrt

from traderadar.options.contracts import OptionContract


@dataclass(frozen=True)
class PricingInputs:
    rate: float | None = None
    dividend_yield: float | None = None
    dividend_schedule_known: bool = False
    discrete_cash_dividends: bool = False
    steps: int = 300
    version: str = "crr-american-continuous-yield-v1"


def payoff(contract: OptionContract, spot: Decimal) -> Decimal:
    if spot < 0:
        raise ValueError("negative spot")
    return max(
        Decimal(0), spot - contract.strike if contract.right == "CALL" else contract.strike - spot
    )


def price(
    contract: OptionContract, spot: Decimal, years: float, iv: float | None, inputs: PricingInputs
) -> Decimal | None:
    if years < 0:
        raise ValueError("negative time to expiry")
    if not contract.standard_deliverable or contract.adjustment_version != "STANDARD":
        return None
    if contract.exercise_style == "UNKNOWN" or contract.settlement == "UNKNOWN":
        return None
    if years == 0:
        return payoff(contract, spot)
    if (
        inputs.rate is None
        or inputs.dividend_yield is None
        or not inputs.dividend_schedule_known
        or inputs.discrete_cash_dividends
        or iv is None
    ):
        return None
    if (
        spot <= 0
        or iv <= 0
        or not isfinite(iv)
        or inputs.steps < 2
        or inputs.steps > 2000
        or not isfinite(inputs.rate)
        or not isfinite(inputs.dividend_yield)
    ):
        raise ValueError("invalid pricing inputs")
    n = inputs.steps
    dt = years / n
    up = exp(iv * sqrt(dt))
    down = 1 / up
    p = (exp((inputs.rate - inputs.dividend_yield) * dt) - down) / (up - down)
    if not 0 <= p <= 1:
        return None
    discount = exp(-inputs.rate * dt)
    s = float(spot)
    k = float(contract.strike)
    sign = 1 if contract.right == "CALL" else -1
    values = [max(sign * (s * up**j * down ** (n - j) - k), 0) for j in range(n + 1)]
    for level in range(n - 1, -1, -1):
        values = [discount * (p * values[j + 1] + (1 - p) * values[j]) for j in range(level + 1)]
        if contract.exercise_style == "AMERICAN":
            values = [
                max(v, sign * (s * up**j * down ** (level - j) - k)) for j, v in enumerate(values)
            ]
    return Decimal(str(values[0]))
