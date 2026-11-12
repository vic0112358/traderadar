import time
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from traderadar.db.models import Base
from traderadar.reversal import report as rep
from traderadar.reversal.dataset import SignalRow
from traderadar.reversal.fit import WeightModel, split_dates
from traderadar.reversal.report import adopt_decision, build_report, evaluate, non_overlapping
from traderadar.reversal.signals import SIGNAL_NAMES

START = date(2024, 1, 1)


def _row(sid, day, signal, fwd):
    sig = {name: 0.5 for name in SIGNAL_NAMES}
    sig["rsi_reversal"] = signal
    return SignalRow(sid, f"S{sid}", day, sig, fwd, fwd)


def _model():
    weights = {name: 0.0 for name in SIGNAL_NAMES}
    weights["rsi_reversal"] = 1.0
    return WeightModel(
        weights=weights,
        means={n: 0.0 for n in SIGNAL_NAMES},
        scales={n: 1.0 for n in SIGNAL_NAMES},
        intercept=0.0,
        horizon=20,
        alpha=1.0,
    )


def _panel(securities, days, top_value, other_value):
    rows = []
    for s in range(securities):
        for d in range(days):
            high = d % 10 == 0
            rows.append(
                _row(
                    s,
                    START + timedelta(days=d),
                    1.0 if high else 0.0,
                    top_value if high else other_value,
                )
            )
    return rows


def test_non_overlapping_sample_count():
    rows = [_row(1, START + timedelta(days=d), 0.5, 0.01) for d in range(25)]
    assert len(non_overlapping(rows, horizon=20)) == 2


def test_adopt_requires_all_three_conditions():
    assert not adopt_decision(top_mean=-0.01, lower_95=0.01, non_overlapping_count=500)
    assert not adopt_decision(top_mean=0.02, lower_95=-0.001, non_overlapping_count=500)
    assert not adopt_decision(top_mean=0.02, lower_95=0.01, non_overlapping_count=199)
    assert not adopt_decision(top_mean=0.02, lower_95=None, non_overlapping_count=500)
    assert not adopt_decision(top_mean=0.0, lower_95=0.01, non_overlapping_count=500)
    assert not adopt_decision(top_mean=0.02, lower_95=0.0, non_overlapping_count=500)
    assert adopt_decision(top_mean=0.02, lower_95=0.01, non_overlapping_count=200)


def _real_panel(negative_clusters):
    rows = []
    for s in range(10):
        for d in range(60):
            high = d % 10 == 0
            bad = negative_clusters and s % 2 == 0 and d < 28
            value = (-0.10 if bad else 0.05) if high else -0.01
            rows.append(_row(s, START + timedelta(days=d), 1.0 if high else 0.0, value))
    return rows


def test_real_bootstrap_lower_bound_gate(monkeypatch):
    monkeypatch.setattr(rep, "MIN_SAMPLES", 20)  # fixture is small; bootstrap settings untouched
    start = time.perf_counter()
    good = evaluate(_real_panel(False), _model())
    mixed = evaluate(_real_panel(True), _model())
    print(f"real bootstrap seconds: {time.perf_counter() - start:.2f}")
    assert good["bootstrap"]["replicates"] == 1000 and good["bootstrap"]["seed"] == 0
    assert good["bootstrap"]["block_days"] == 28
    assert good["non_overlapping_count"] >= 20
    assert good["bootstrap"]["lower_95"] > 0 and good["adopt"] is True
    assert mixed["top_decile_mean_excess"] > 0
    assert mixed["bootstrap"]["lower_95"] <= 0 and mixed["adopt"] is False


def test_per_signal_counts_and_inconclusive(monkeypatch):
    monkeypatch.setattr(rep, "summarize", lambda rows, **kw: {"lower_95": 0.01})
    big = evaluate(_panel(200, 40, 0.03, -0.01), _model())["per_signal"]
    small = evaluate(_panel(50, 40, 0.03, -0.01), _model())["per_signal"]
    assert big["rsi_reversal"]["non_overlapping_count"] == 400
    assert big["rsi_reversal"]["inconclusive"] is False
    assert small["rsi_reversal"]["non_overlapping_count"] == 100
    assert small["rsi_reversal"]["inconclusive"] is True
    assert all(v["inconclusive"] for v in small.values())


def test_caveats_present(monkeypatch):
    monkeypatch.setattr(rep, "summarize", lambda rows, **kw: {"lower_95": 0.01})
    caveats = evaluate(_panel(50, 40, 0.03, -0.01), _model())["caveats"]
    assert (
        "Universe current eligible set, not historical listing; results may optimistic." in caveats
    )


def test_evaluate_gates_end_to_end(monkeypatch):
    calls = []

    def stub(rows, **kw):
        calls.append(kw)
        return {"lower_95": 0.01, "count": len(rows)}

    monkeypatch.setattr(rep, "summarize", stub)
    ok = evaluate(_panel(200, 40, 0.03, -0.01), _model())
    assert calls[0] == {"seed": 0, "replicates": 1000, "block_days": 28}
    assert ok["top_decile_mean_excess"] == pytest.approx(0.03)
    assert ok["hit_rate"] == 1.0
    assert ok["non_overlapping_count"] == 400
    assert ok["adopt"] is True
    assert ok["per_signal"]["rsi_reversal"]["top_decile_mean_excess"] == pytest.approx(0.03)
    assert evaluate(_panel(200, 40, -0.03, 0.01), _model())["adopt"] is False
    assert evaluate(_panel(50, 40, 0.03, -0.01), _model())["adopt"] is False


def _spec(**over):
    spec = dict(
        hypothesis="reversal score",
        dataset_manifest={"coverage": "reconstructed_current_universe"},
        policy_hash="h",
        strategy_versions=["LONG_CALL_TIMING_V4"],
        folds=[
            dict(
                train_start="2023-01-02",
                train_end="2023-06-01",
                test_start="2023-07-01",
                test_end="2023-08-01",
            )
        ],
        holdout_start="2024-02-01",
        holdout_end="2024-12-31",
        outcome_ids=[],
    )
    spec.update(over)
    return spec


def _session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return Session(engine)


def _history():
    rows = []
    for s in range(6):
        for d in range(200):
            day = START + timedelta(days=d)
            rows.append(_row(s, day, ((s * 7 + d * 3) % 10) / 10, ((s * 5 + d) % 9) / 100))
    return rows


NOW = datetime(2025, 1, 15, 20, tzinfo=UTC)


def test_report_registers_before_reading_holdout(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("run called before registration succeeded")

    def fit_boom(*a, **k):
        raise AssertionError("fit called before registration succeeded")

    monkeypatch.setattr(rep, "run", boom)
    monkeypatch.setattr(rep, "ridge_fit", fit_boom)
    monkeypatch.setattr(rep, "predict", fit_boom)
    spec = _spec()
    del spec["holdout_start"]
    with _session() as session, pytest.raises(ValueError):
        build_report(session, rows=_history(), trial_spec=spec, now=NOW)


def test_register_precedes_run_and_report_has_trial_id(monkeypatch):
    order = []
    real_register, real_run = rep.register, rep.run
    monkeypatch.setattr(
        rep, "register", lambda *a, **k: order.append("register") or real_register(*a, **k)
    )
    monkeypatch.setattr(rep, "run", lambda *a, **k: order.append("run") or real_run(*a, **k))
    with _session() as session:
        rows = _history()
        _, test = split_dates([r.session for r in rows])
        spec = _spec(holdout_start=test.entry.isoformat(), holdout_end=test.end.isoformat())
        out = build_report(session, rows=rows, trial_spec=spec, now=NOW)
    assert order == ["register", "run"]
    assert out["trial_id"]


def test_test_rows_never_reach_the_fit(monkeypatch):
    seen = []
    real_fit = rep.ridge_fit
    monkeypatch.setattr(rep, "ridge_fit", lambda r, **k: seen.append(list(r)) or real_fit(r, **k))
    rows = _history()
    train, test = split_dates([r.session for r in rows])
    spec = _spec(holdout_start=test.entry.isoformat(), holdout_end=test.end.isoformat())
    with _session() as session:
        base = build_report(session, rows=rows, trial_spec=spec, now=NOW)
    assert seen[0] and all(r.session <= train.end for r in seen[0])
    changed = [
        _row(r.security_id, r.session, 1.0, 5.0) if r.session >= test.entry else r for r in rows
    ]
    with _session() as session:
        other = build_report(session, rows=changed, trial_spec=spec, now=NOW)
    assert base["model"]["weights"] == other["model"]["weights"]
    assert base["model"]["intercept"] == other["model"]["intercept"]


def _history_split_horizons():
    rows = []
    for s in range(6):
        for d in range(200):
            day = START + timedelta(days=d)
            sig = {name: 0.5 for name in SIGNAL_NAMES}
            sig["rsi_reversal"] = ((s * 7 + d * 3) % 10) / 10
            rows.append(SignalRow(s, f"S{s}", day, sig, 0.10, -0.10))
    return rows


@pytest.mark.parametrize("horizon, expected", [(10, 0.10), (20, -0.10)])
def test_build_report_uses_own_forward_field(horizon, expected):
    rows = _history_split_horizons()
    _, test = split_dates([r.session for r in rows])
    spec = _spec(holdout_start=test.entry.isoformat(), holdout_end=test.end.isoformat())
    with _session() as session:
        out = build_report(session, rows=rows, trial_spec=spec, horizon=horizon, now=NOW)
    assert out["model"]["horizon"] == horizon
    assert out["top_decile_mean_excess"] == pytest.approx(expected)


def test_build_report_rejects_other_horizon():
    with _session() as session, pytest.raises(ValueError):
        build_report(session, rows=_history(), trial_spec=_spec(), horizon=15, now=NOW)
