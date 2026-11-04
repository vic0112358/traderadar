from datetime import date, timedelta

import pytest

from traderadar.features.contracts import FeatureBar
from traderadar.market.calendar import NYSECalendar
from traderadar.strategies.eligibility import drawdown_eligibility

END = date(2026, 10, 9)
CALENDAR = NYSECalendar()


def history(close=61):
    return [
        FeatureBar(session_date=d, open=close, high=100, low=close - 1, close=close, volume=1)
        for d in CALENDAR.sessions(END - timedelta(weeks=52), END)
    ]


@pytest.mark.parametrize("close,status", [(61, "PASS"), (60, "FAIL"), (59, "FAIL")])
def test_boundary_and_current_close(close, status):
    evidence = drawdown_eligibility(history(close), CALENDAR, END)
    assert evidence["status"] == status
    assert evidence["drawdown_pct"] == 100 - close
    assert evidence["current_close"] == close
    assert evidence["threshold_pct"] == 40


@pytest.mark.parametrize("mutation", ["missing", "ipo", "nan_high", "nan_close", "basis", "ohlc"])
def test_unknown_history(mutation):
    bars = history()
    if mutation == "missing":
        bars.pop(50)
    elif mutation == "ipo":
        bars = bars[-55:]
    elif mutation == "nan_high":
        bars[50].high = float("nan")
    elif mutation == "nan_close":
        bars[50].close = float("nan")
    elif mutation == "basis":
        bars[50].price_basis = "TOTAL_RETURN"
    else:
        bars[-1].low = 80
    assert drawdown_eligibility(bars, CALENDAR, END)["status"] == "UNKNOWN"


def test_outside_window_and_future_high_do_not_affect_gate():
    bars = history()
    extra = bars[0].model_copy(
        update={"session_date": END - timedelta(weeks=52, days=1), "high": 900}
    )
    future = bars[-1].model_copy(update={"session_date": END + timedelta(days=3), "high": 1000})
    evidence = drawdown_eligibility([extra, *bars, future], CALENDAR, END)
    assert evidence["status"] == "PASS" and evidence["high"] == 100
    assert drawdown_eligibility(bars, CALENDAR, END, 30)["status"] == "FAIL"


@pytest.mark.parametrize("gate", [None, "PASS", {}, {"status": "READY"}, {"status": []}])
def test_evaluator_requires_explicit_known_gate(gate):
    from traderadar.strategies.config import LongCallConfig
    from traderadar.strategies.contracts import StrategyInput
    from traderadar.strategies.long_call import evaluate_long_call

    inputs = StrategyInput(
        security_id=1,
        symbol="ABC",
        signal_session=END,
        eligibility_evidence={} if gate is None else {"drawdown_52w": gate},
    )
    results = evaluate_long_call(inputs, LongCallConfig())
    assert all(r.state == "NOT_EVALUABLE" for r in results)
    assert all("DRAWDOWN_52W_ELIGIBILITY_UNAVAILABLE" in r.reasons for r in results)
    assert all(r.score is None for r in results)


@pytest.mark.parametrize("status,state", [("UNKNOWN", "NOT_EVALUABLE"), ("FAIL", "NO_SETUP")])
def test_evaluator_unknown_or_failed_gate_blocks_without_features(status, state):
    from traderadar.strategies.config import LongCallConfig
    from traderadar.strategies.contracts import StrategyInput
    from traderadar.strategies.long_call import evaluate_long_call

    gate = {"status": status, "reasons": None}
    inputs = StrategyInput(
        security_id=1,
        symbol="ABC",
        signal_session=END,
        eligibility_evidence={"drawdown_52w": gate},
    )
    results = evaluate_long_call(inputs, LongCallConfig())
    assert all(r.state == state and r.reasons and r.score is None for r in results)
    assert all(r.evidence["drawdown_52w"] == gate for r in results)
