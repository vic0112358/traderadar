from datetime import date, timedelta

from traderadar.reversal.dataset import SignalRow
from traderadar.reversal.fit import WeightModel, predict, ridge_fit, split_dates
from traderadar.reversal.signals import SIGNAL_NAMES


def _row(session, sid, signals, fwd20):
    full = {name: 0.5 for name in SIGNAL_NAMES}
    full.update(signals)
    return SignalRow(sid, f"S{sid}", session, full, fwd20, fwd20)


def test_no_test_date_in_training():
    dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(200)]
    train, test = split_dates(dates)
    assert train.end < test.entry
    sessions_between = [d for d in dates if train.end < d < test.entry]
    assert len(sessions_between) >= 20
    assert train.entry == dates[0]
    assert test.end == dates[-1]
    assert train.end == dates[139]


def test_zero_variance_signal_gets_zero_weight():
    day = date(2024, 1, 2)
    rows = [_row(day, i, {"higher_low": float(i % 3)}, 0.01 * i) for i in range(10)]
    model = ridge_fit(rows, horizon=20)
    assert model.weights["rsi_reversal"] == 0.0
    assert model.weights["pml_hold"] == 0.0


def test_ridge_recovers_known_weight():
    rows = []
    for d in range(30):
        day = date(2024, 1, 2) + timedelta(days=d)
        for i in range(8):
            rsi = float((i * 3 + d) % 8)
            noise = float((i * 5 + d * 2) % 7)
            rows.append(_row(day, i, {"rsi_reversal": rsi, "higher_low": noise}, 2 * rsi))
    model = ridge_fit(rows, horizon=20)
    assert isinstance(model, WeightModel)
    w = model.weights
    assert w["rsi_reversal"] > 0
    assert w["rsi_reversal"] == max(w.values(), key=abs)


def test_predict_none_on_missing_signal():
    rows = [_row(date(2024, 1, 2), i, {"higher_low": float(i)}, 0.01 * i) for i in range(6)]
    model = ridge_fit(rows, horizon=20)
    bad = _row(date(2024, 1, 3), 1, {"rsi_reversal": None}, None)
    assert predict(model, bad) is None
    assert predict(model, rows[0]) is not None
