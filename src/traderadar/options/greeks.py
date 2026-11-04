"""Finite difference sensitivity: theta per calendar day, vega per percentage point."""

from decimal import Decimal
from typing import Any

from traderadar.options.contracts import OptionContract
from traderadar.options.pricing import PricingInputs, price


def greeks(
    contract: OptionContract, spot: Decimal, years: float, iv: float, inputs: PricingInputs
) -> dict[str, Any]:
    h = max(spot * Decimal(".001"), Decimal(".001"))
    b, u, d, v, t = (
        price(contract, s, y, i, inputs)
        for s, y, i in (
            (spot, years, iv),
            (spot + h, years, iv),
            (spot - h, years, iv),
            (spot, years, iv + 0.01),
            (spot, max(0, years - 1 / 365), iv),
        )
    )
    if any(x is None for x in (b, u, d, v, t)):
        return dict(delta=None, gamma=None, theta=None, vega=None, status="UNSUPPORTED_INPUTS")
    assert b is not None and u is not None and d is not None and v is not None and t is not None
    return dict(
        delta=float((u - d) / (2 * h)),
        gamma=float((u - 2 * b + d) / (h * h)),
        theta=float(t - b),
        vega=float(v - b),
        status="MODEL",
    )


def convert_provider_greeks(
    theta: float | None, vega: float | None, *, theta_per_year: bool, vega_per_unit_fraction: bool
) -> dict[str, Any]:
    return dict(
        theta=None if theta is None else theta / (365 if theta_per_year else 1),
        vega=None if vega is None else vega / (100 if vega_per_unit_fraction else 1),
        conversion="annual theta /365; unit-fraction vega /100 when applicable",
    )


def iv_percentile(
    current: float, history: list[float], *, comparable_definition: str | None
) -> float | None:
    if not history or not comparable_definition:
        return None
    return 100 * sum(v <= current for v in history) / len(history)


def solve_iv(
    contract: OptionContract,
    spot: Decimal,
    years: float,
    observed_mid: Decimal,
    inputs: PricingInputs,
    *,
    tolerance: Decimal = Decimal("0.00001"),
    iterations: int = 80,
) -> dict[str, float | str | None]:
    """Bounded CRR inversion; unsupported terms and unsolved prices remain unknown."""
    if years <= 0 or observed_mid < 0:
        return {"iv": None, "status": "INVALID_EXPIRY_OR_PRICE"}
    low, high = 0.01, 5.0
    low_price = price(contract, spot, years, low, inputs)
    high_price = price(contract, spot, years, high, inputs)
    if low_price is None or high_price is None:
        return {"iv": None, "status": "UNSUPPORTED_INPUTS"}
    if not low_price <= observed_mid <= high_price:
        return {"iv": None, "status": "OUTSIDE_SOLVER_BOUNDS"}
    for _ in range(iterations):
        mid = (low + high) / 2
        value = price(contract, spot, years, mid, inputs)
        if value is None:
            return {"iv": None, "status": "MODEL_FAILURE"}
        if abs(value - observed_mid) <= tolerance:
            return {"iv": mid, "status": "SOLVED"}
        if value < observed_mid:
            low = mid
        else:
            high = mid
    return {"iv": None, "status": "NO_CONVERGENCE"}
