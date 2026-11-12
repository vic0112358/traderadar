# Reversal-Aware Long-Call Scoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure reversal signals out of sample against excess returns, fit one volatility-normalized global model, and produce a candidate `LONG_CALL_TIMING_V4` score that is used for ranking only after it passes a preregistered adoption gate.

**Architecture:** A pure signal module turns stored feature snapshots and cached bars into graded, ATR-normalized values. A dataset builder pairs each signal with forward excess returns at 10 and 20 sessions. A pure-Python ridge fit runs on the oldest 70% of signal dates. The existing preregistration and bootstrap in `validation/` evaluate the held-out 30%. The candidate score is computed beside the current score and used only when `long_call.reversal_adopted` is true.

**Tech Stack:** Python 3.11, pydantic, Typer, SQLAlchemy (all existing). No new dependencies: the ridge solver is written in pure Python because `numpy` is not a declared dependency.

**Spec:** `docs/superpowers/specs/2026-11-12-reversal-scoring-design.md`

## Global Constraints

- Outcome: forward excess return over the eligible universe on the same dates, at 10 and 20 trading sessions.
- Fit on the oldest 70% of signal dates; test on the most recent 30%; embargo of 20 sessions between them (matches `TrialSpec.embargo_sessions` default, minimum 20).
- One global model; no per-ticker parameters.
- Every price-based distance is in ATR units of the ticker's own ATR14.
- Adoption gate (resolves the spec's open item): adopt only if, on the held-out 30%, (a) the top-decile 20-session excess return is above zero, (b) its bootstrap 95% lower bound (`validation.metrics.summarize`, seed 0, 1000 replicates, 28-day blocks) is above zero, and (c) there are at least 200 non-overlapping samples. Otherwise `reversal_adopted` stays false.
- Fitting method (resolves the spec's open item): ridge regression with alpha = 1.0 on standardized signals, target = cross-sectional percentile rank of the 20-session excess return on each date.
- Windows (resolves the spec's open items):
  - RSI: distance below 40, share of the last 10 sessions below 40, 5-session RSI slope.
  - StochRSI cross: recency window of 5 sessions.
  - Volume dry-up: slope of `rvol20` over the last 5 sessions.
  - EMA50 and pml hold: sessions held counted over the last 10 sessions.
  - Resistance: 5-session window for higher highs.
  - MACD histogram contraction: 3-session slope of `macd_histogram`.
  - Volatility contraction: `atr_pct` percentile over the trailing 252 sessions. The realized-volatility variant is dropped (resolves the spec's last open item); keep only `atr_pct`.
  - Relative strength: 20-session return rank across the eligible universe on the same date.
- Non-goals: no per-ticker parameters; no MACD zero-cross; no entry-timing fields; no change to universe rules, eligibility checks, or feature-engine calculations.
- Stored `LONG_CALL_TIMING_V3` observations are not rewritten. The candidate contract is `LONG_CALL_TIMING_V4`.
- Preregistration: every evaluation is registered through `traderadar.validation.service.register` before `run`. Holdout data is not read until the trial is registered.

## Review Focus

1. Warm-up and missing values (a feature in WARMUP, UNDEFINED or None): the signal is absent for that row and is excluded from fit and test, never treated as zero. Test: Task 1 `test_missing_inputs_yield_none`.
2. Overlapping forward windows: consecutive signal dates overlap, so naive row counts overstate the sample. Test: Task 4 `test_non_overlapping_sample_count`.
3. Leakage across the split: a test-period date must never appear in training, and the embargo must separate the two periods. Test: Task 3 `test_no_test_date_in_training`.
4. Constant or near-constant signal column (zero variance) in the ridge fit: must not divide by zero; the signal gets weight 0 and is reported. Test: Task 3 `test_zero_variance_signal_gets_zero_weight`.
5. A security with fewer than 20 forward sessions: its forward return is absent for the 20-session horizon, not padded. Test: Task 2 `test_forward_return_absent_near_end_of_history`.

---

### Task 1: Graded reversal signals

**Files:**
- Create: `src/traderadar/reversal/__init__.py`
- Create: `src/traderadar/reversal/signals.py`
- Test: `tests/test_reversal_signals.py`

**Interfaces:**
- Consumes: a `dict[str, float | None]` of the stored feature values for one (security, session), keyed by the feature names in the spec (`rsi14`, `stochrsi_k`, `stochrsi_d`, `rvol20`, `ema50`, `pml`, `atr14`, `macd_histogram`, `atr_pct`, `close`, `nearest_resistance`, `prior_swing_high`, `cmf`, `ema20_slope5`, `ema50_slope5`, `return_pct`, plus the history series needed for the windows).
- Produces:
  - `SIGNAL_NAMES: tuple[str, ...]`: the 12 signal names in fixed order (`rsi_reversal`, `stochrsi_cross`, `volume_dryup`, `ema50_hold`, `pml_hold`, `resistance_pressure`, `macd_contraction`, `selling_exhaustion`, `higher_low`, `volatility_contraction`, `relative_strength`, `bollinger_reclaim`). Relative strength is filled in Task 2, so this task returns `None` for it.
  - `compute_signals(series: SignalSeries) -> dict[str, float | None]`, where `SignalSeries` is a frozen dataclass of the per-session history lists needed by the windows.

- [ ] **Step 1: Write failing tests**

Tests, one per signal, each asserting a value on a hand-built `SignalSeries`:
- `test_missing_inputs_yield_none`: RSI history contains `None` at the latest session, so `rsi_reversal` is `None`, and every other signal that depends on it is `None`.
- `test_rsi_reversal_rises_with_depth_and_slope`: a deeper and rising RSI history scores higher than a shallower one.
- `test_stochrsi_cross_needs_cross_below_forty`: a %K-over-%D cross with `stochrsi_k` below 40 in the last 5 sessions scores positive; the same cross above 40 scores 0.
- `test_ema50_hold_counts_sessions_in_atr_units`: close at or above EMA50 for 3 sessions gives a hold count of 3; distance is `(close - ema50) / atr14`.
- `test_volatility_contraction_uses_atr_pct_percentile`: `atr_pct` at the bottom of its trailing 252-session range scores 1.0; at the top scores 0.0.

Run each: `uv run pytest tests/test_reversal_signals.py -v`. Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 2: Implement `signals.py`**

Define `SignalSeries` as a frozen dataclass with one list per feature, ordered oldest to newest, the latest value last. `compute_signals` returns each signal as a float in [0, 1] (a graded score), or `None` when any input it needs is `None`. Clip each graded component to [0, 1]. Use the windows from Global Constraints. The implementer chooses the exact grading function within [0, 1], monotone in the stated direction; add one assertion per monotonicity claim.

- [ ] **Step 3: Run tests to verify they pass**

Run: `uv run pytest tests/test_reversal_signals.py -v`
Expected: PASS (5 tests)

- [ ] **Step 4: Commit**

```bash
git add src/traderadar/reversal tests/test_reversal_signals.py
git commit -m "feat(reversal): add graded reversal signals"
```

---

### Task 2: Signal dataset with forward excess returns

**Files:**
- Create: `src/traderadar/reversal/dataset.py`
- Test: `tests/test_reversal_dataset.py`

**Interfaces:**
- Consumes: `compute_signals`, `SignalSeries`, `SIGNAL_NAMES` from Task 1; `load_chart_series`-style reads of `feature_snapshots` (see `src/traderadar/features/repository.py`); `daily_prices` for close history.
- Produces:
  - `SignalRow` (frozen dataclass): `security_id: int`, `symbol: str`, `session: date`, `signals: dict[str, float | None]`, `fwd_excess_10: float | None`, `fwd_excess_20: float | None`.
  - `build_dataset(session: Session, *, start: date, end: date, provider: str = "yfinance") -> list[SignalRow]`.
  - Forward excess return: `(close[t+h] / close[t] - 1) - mean over the eligible universe on date t of the same quantity`, for `h` in 10 and 20 sessions.
  - Relative strength (signal 11) is filled here: the 20-session return rank percentile across the eligible universe on date t, in [0, 1].

- [ ] **Step 1: Write failing tests**

- `test_forward_return_absent_near_end_of_history`: a security with 15 sessions after date t has `fwd_excess_20 is None` and `fwd_excess_10` set.
- `test_excess_return_subtracts_universe_mean`: two securities on the same date with forward returns 10% and 4%, universe mean 7%: excess values are +3% and -3%.
- `test_relative_strength_ranks_within_date`: three securities with 20-session returns 1%, 5%, 9% on the same date get 0.0, 0.5, 1.0.

Run: `uv run pytest tests/test_reversal_dataset.py -v`. Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 2: Implement `dataset.py`**

Load `feature_snapshots` for `timeframe == "1d"` and `provider`, and `daily_prices` for close, both restricted to the date range plus the lookback each signal needs. For each date, compute the eligible universe as the securities with a snapshot on that date. Compute universe mean forward return per horizon and the relative-strength ranks, then subtract and rank. Do not forward-fill.

- [ ] **Step 3: Run tests to verify they pass**

Run: `uv run pytest tests/test_reversal_dataset.py -v`
Expected: PASS (3 tests)

- [ ] **Step 4: Commit**

```bash
git add src/traderadar/reversal/dataset.py tests/test_reversal_dataset.py
git commit -m "feat(reversal): build signal dataset with forward excess returns"
```

---

### Task 3: Chronological split and ridge fit

**Files:**
- Create: `src/traderadar/reversal/fit.py`
- Test: `tests/test_reversal_fit.py`

**Interfaces:**
- Consumes: `SignalRow`, `SIGNAL_NAMES` from Tasks 1–2.
- Produces:
  - `split_dates(dates: list[date], *, train_fraction: float = 0.7, embargo_sessions: int = 20) -> tuple[Interval, Interval]`: the train interval is the oldest 70% of distinct signal dates; the test interval starts `embargo_sessions` sessions after the last training date. Reuse `validation.splits.chronological_split` and `validation.splits.Interval`.
  - `ridge_fit(rows: list[SignalRow], *, horizon: int, alpha: float = 1.0) -> WeightModel`, with `WeightModel` a frozen dataclass: `weights: dict[str, float]`, `means: dict[str, float]`, `scales: dict[str, float]`, `intercept: float`, `horizon: int`, `alpha: float`. Pure Python: standardize each signal on the training rows, solve `(XᵀX + alpha·I) w = Xᵀy` by Gaussian elimination.
  - `predict(model: WeightModel, row: SignalRow) -> float | None`: `None` if any signal is `None`.

- [ ] **Step 1: Write failing tests**

- `test_no_test_date_in_training`: the train interval's end is strictly before the test interval's start, and the gap is at least 20 sessions.
- `test_zero_variance_signal_gets_zero_weight`: a signal constant across all training rows has weight 0.0 and no exception is raised.
- `test_ridge_recovers_known_weight`: synthetic rows where the target equals 2 × standardized `rsi_reversal` plus no noise: the fitted `rsi_reversal` weight is positive and the largest in absolute value.
- `test_predict_none_on_missing_signal`: a row with one `None` signal gives `predict(...) is None`.

Run: `uv run pytest tests/test_reversal_fit.py -v`. Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 2: Implement `fit.py`**

Use `validation.splits.chronological_split` for the split. Drop rows with any `None` signal or a `None` target before fitting. Solve the normal equations with Gaussian elimination with partial pivoting, written in pure Python.

- [ ] **Step 3: Run tests to verify they pass**

Run: `uv run pytest tests/test_reversal_fit.py -v`
Expected: PASS (4 tests)

- [ ] **Step 4: Commit**

```bash
git add src/traderadar/reversal/fit.py tests/test_reversal_fit.py
git commit -m "feat(reversal): add chronological split and ridge fit"
```

---

### Task 4: Preregistered out-of-sample report

**Files:**
- Create: `src/traderadar/reversal/report.py`
- Test: `tests/test_reversal_report.py`

**Interfaces:**
- Consumes: `WeightModel`, `predict`, `split_dates` from Task 3; `Evidence`, `summarize` from `traderadar.validation.metrics`; `register`, `run` from `traderadar.validation.service`.
- Produces:
  - `non_overlapping(rows: list[SignalRow], *, horizon: int) -> list[SignalRow]`: keeps every `horizon`-th distinct signal date per security (the first date kept, then every `horizon` sessions after it).
  - `evaluate(rows: list[SignalRow], model: WeightModel) -> dict[str, Any]`: on the test rows only, returns `{"top_decile_mean_excess": float, "bootstrap": dict, "non_overlapping_count": int, "hit_rate": float, "adopt": bool, "per_signal": {name: {...}}}`. `adopt` is true only when all three conditions in Global Constraints hold.
  - `build_report(session, *, rows: list[SignalRow], trial_spec: dict, now: datetime | None = None) -> dict[str, Any]`: calls `register(session, trial_spec)` first, then computes `evaluate`, then `run(session, trial_id)`, and returns the report dict including `trial_id`.

- [ ] **Step 1: Write failing tests**

- `test_non_overlapping_sample_count`: 25 consecutive dates for one security at horizon 20 keeps 2 rows.
- `test_adopt_requires_all_three_conditions`: each of three synthetic evaluations fails exactly one condition (top-decile mean ≤ 0; lower bound ≤ 0; fewer than 200 samples) and `adopt` is false; a fourth passes all three and `adopt` is true.
- `test_report_registers_before_reading_holdout`: `build_report` with a `trial_spec` that has no `holdout_start` raises before `run` is called (assert via monkeypatching `run` to fail if called first).

Run: `uv run pytest tests/test_reversal_report.py -v`. Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 2: Implement `report.py`**

Build `Evidence` rows from test-period `SignalRow`s using the 20-session excess return. Top decile is the rows whose `predict` score is at or above the 90th percentile of test scores. Hit rate is the fraction of top-decile rows with positive excess return. Per-signal entries use the single signal's standardized value as the score. Use `summarize(rows, seed=0, replicates=1000, block_days=28)`.

- [ ] **Step 3: Run tests to verify they pass**

Run: `uv run pytest tests/test_reversal_report.py -v`
Expected: PASS (3 tests)

- [ ] **Step 4: Commit**

```bash
git add src/traderadar/reversal/report.py tests/test_reversal_report.py
git commit -m "feat(reversal): add preregistered out-of-sample report"
```

---

### Task 5: Candidate score contract `LONG_CALL_TIMING_V4`

**Files:**
- Create: `src/traderadar/reversal/score.py`
- Modify: `src/traderadar/strategies/config.py` (add `reversal_adopted: bool = False` to `LongCallConfig`, and `strategy_version` stays `"LONG_CALL_TIMING_V3"` until adoption)
- Test: `tests/test_reversal_score.py`

**Interfaces:**
- Consumes: `WeightModel`, `predict` from Task 3; `compute_signals` from Task 1.
- Produces:
  - `candidate_score(model: WeightModel, signals: dict[str, float | None]) -> float | None`: the model prediction mapped to 0–80 points by rank within the scan (the scan supplies the rank; this function returns the raw prediction).
  - `ranking_key(config: LongCallConfig, v3_key: tuple, v4_score: float | None) -> tuple`: when `config.reversal_adopted` is false, returns `v3_key` unchanged; when true, returns `(-(v4_score or float("-inf")),) + v3_key`.

- [ ] **Step 1: Write failing tests**

- `test_v3_order_unchanged_when_not_adopted`: with `reversal_adopted=False`, `ranking_key` returns the v3 key object.
- `test_v4_order_used_when_adopted`: with `reversal_adopted=True`, a candidate with a higher v4 score sorts first even with a worse v3 key.
- `test_default_is_not_adopted`: `LongCallConfig().reversal_adopted is False`.

Run: `uv run pytest tests/test_reversal_score.py -v`. Expected: FAIL.

- [ ] **Step 2: Implement `score.py` and the config field**

Add the field to `LongCallConfig` in `src/traderadar/strategies/config.py`. Implement the two functions above.

- [ ] **Step 3: Run tests to verify they pass**

Run: `uv run pytest tests/test_reversal_score.py tests/test_long_call_setups.py -v`
Expected: PASS. The existing setup tests must still pass, which confirms the V3 contract is unchanged.

- [ ] **Step 4: Commit**

```bash
git add src/traderadar/reversal/score.py src/traderadar/strategies/config.py tests/test_reversal_score.py
git commit -m "feat(reversal): add candidate V4 score behind adoption flag"
```

---

### Task 6: CLI commands

**Files:**
- Create: `src/traderadar/reversal/cli.py`
- Modify: `src/traderadar/cli.py` (register a `reversal` Typer group, same pattern as the existing `scan_app`)
- Test: `tests/test_reversal_cli.py`

**Interfaces:**
- Consumes: `build_dataset`, `ridge_fit`, `build_report` from Tasks 2–4; `settings` loading as other commands do.
- Produces:
  - `traderadar reversal dataset --start YYYY-MM-DD --end YYYY-MM-DD`: prints row count and writes nothing.
  - `traderadar reversal report --start YYYY-MM-DD --end YYYY-MM-DD --horizon {10,20}`: fits on the train split, registers the trial, runs the holdout evaluation, prints the JSON report. Exit code 1 if the database is not up to date (same check as `scan long-call`).

- [ ] **Step 1: Write failing tests**

- `test_reversal_help_lists_commands`: `reversal --help` lists `dataset` and `report`.
- `test_report_refuses_stale_database`: on an uninitialized database, `report` exits 1 with the "upgrade" message (follows `test_scan_missing_database_does_not_initialize`).

Run: `uv run pytest tests/test_reversal_cli.py -v`. Expected: FAIL.

- [ ] **Step 2: Implement the CLI and register it**

Follow the error handling and `--format json` pattern used by `scan long-call`.

- [ ] **Step 3: Run tests to verify they pass**

Run: `uv run pytest tests/test_reversal_cli.py -v`
Expected: PASS (2 tests)

- [ ] **Step 4: Commit**

```bash
git add src/traderadar/reversal/cli.py src/traderadar/cli.py tests/test_reversal_cli.py
git commit -m "feat(cli): add reversal dataset and report commands"
```

---

### Task 7: Backfill and first evaluation run

**Files:** none modified in the repository. This task runs the commands and records the results.

- [ ] **Step 1: Backfill features for the full cached history**

Run: `uv run traderadar --format json features compute --since 2024-10-09 --all-cached`
Expected: a JSON summary with `failed` equal to 0. Record the `computed` count.

- [ ] **Step 2: Build the dataset**

Run: `uv run traderadar --format json reversal dataset --start 2024-10-09 --end 2026-11-11`
Expected: a row count greater than 0. Record it.

- [ ] **Step 3: Run the preregistered report**

Run: `uv run traderadar --format json reversal report --start 2024-10-09 --end 2026-11-11 --horizon 20`
Expected: a JSON report with `trial_id`, `top_decile_mean_excess`, `bootstrap`, `non_overlapping_count`, `hit_rate`, `adopt`, and `per_signal`. Save the output to `.traderadar/reports/reversal-20-2026-11-12.json`.

- [ ] **Step 4: Report the result, do not change the adoption flag**

Post the report to the partner. `reversal_adopted` stays `False` regardless of `adopt`. Adoption is a separate, reviewed config change.

---

## Self-review

- **Spec coverage:** the 12 signals (Task 1–2), the 1 stored feature set (Task 1 inputs), the 70/30 split with embargo (Task 3), the ridge fit (Task 3), the preregistered holdout (Task 4), the adoption gate (Task 4), the candidate V4 contract not used until adopted (Task 5), the CLI (Task 6), and the backfill and run (Task 7) are each covered. Exclusions (MACD zero-cross, entry-timing fields, per-ticker parameters) are not implemented anywhere.
- **Open items resolved:** adoption threshold, fitting method, windows, and the volatility variant are fixed in Global Constraints.
- **Type consistency:** `SignalRow`, `WeightModel`, `split_dates`, `ridge_fit`, `predict`, `evaluate`, `build_report`, `candidate_score`, and `ranking_key` are defined in one task and used with the same names afterward.
- **Review Focus:** each of the five lines maps to a named test in its owning task.
