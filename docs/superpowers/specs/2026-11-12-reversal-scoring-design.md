# Reversal-aware long-call scoring — design

## Goal

Score reversal setups (for example USO on 2026-11-03: RSI recovering from below 40, StochRSI crossing up low, volume drying up, holding the 50 EMA and prior-month low) higher than the current score does. Weights come from measured out-of-sample evidence, not from hand-set points.

## Decisions (agreed in brainstorming)

- **Approach:** volatility-normalized, one global model across the universe, checked on held-back data. No per-ticker fitted parameters.
- **Outcome measure:** forward excess return over the eligible universe on the same dates, at 10 and 20 trading sessions.
- **History:** backfill features for the full cached bar history (about two years), locally, from the cache. No network calls.
- **Split:** fit on the oldest ~70% of signal dates, test on the most recent ~30%.
- **Signals in scope:** the seven graded signals below, the five added signals, and the stored-but-unscored features listed under "Stored features".
- **Signals out of scope:** MACD zero-cross, and the entry-timing fields.

## Signals

Each signal is graded, not binary. Price-based distances are in ATR units of that ticker's own volatility.

Graded versions of the original seven:

1. **RSI reversal:** RSI14 distance below 40, share of the last 10 sessions spent below 40, and the 5-session RSI slope.
2. **StochRSI cross:** %K over %D cross, scored higher when it occurs below 40 (more if below 20) and recently.
3. **Volume dry-up:** slope of 20-session relative volume while downside momentum fades.
4. **Holding the 50 EMA:** sessions held, and distance to the EMA50 in ATR units.
5. **Holding the prior-month low (pml):** sessions held, and distance in ATR units.
6. **Pressing resistance:** distance to the nearest resistance in ATR units, and recent higher highs.
7. **MACD histogram contraction:** slope of the histogram as it moves toward zero.

Added signals:

8. **Selling exhaustion:** a down bar on above-average volume, followed by a close in the upper half of its range.
9. **Higher low:** latest swing low above the prior swing low.
10. **Volatility contraction:** ATR (or realized volatility) in a low percentile of the trailing year.
11. **Relative strength:** 20-session return ranked against the eligible universe on the same date.
12. **Bollinger reclaim:** price back above the lower band, with %B rising.

## Stored features

Already calculated, not in the score today. Each is measured and may be added:

- `cmf` and its zero-cross (money-flow turning up).
- StochRSI cross events, with session, age, and location.
- EMA20 and EMA50 slopes (5 and 10 sessions).
- `rvol30` (confirmation of the volume dry-up).
- `rv20`, `rv60`, and `atr_pct` (volatility contraction).
- `return_pct` (basis for relative strength).
- EMA50 touch history: `bars_since_ema50_touch`, `ema50_touch_count`, `ema50_first_retest`.
- Liquidity sweep events (`smc_sweep_events`, `smc_latest_sweep`): a sweep followed by a reclaim.
- Change of character (CHoCH): `smc_latest_break` flipping from bearish to bullish.

## Method

1. **Backfill features** for the full cached bar history, with the existing feature engine and the existing `features compute --since` command. No change to the engine's calculation rules.
2. **Build the signal dataset:** one row per (ticker, signal date) with each signal's graded value, forward excess return at 10 and 20 sessions, and the date.
3. **Fit** a single global model on the oldest ~70% of signal dates. Output: a weight per signal. Use a method that suits rank-based outcomes, such as a regularized linear model on rank-normalized excess returns.
4. **Test** on the most recent ~30%. Report, per signal and for the combined score: out-of-sample excess return, hit rate, and whether the top-decile score beats the universe.
5. **Adopt only if** the out-of-sample result clears a threshold set in the plan. Otherwise keep the current score and report the result.

## Score contract

- The current 80-point technical score stays as it is. Stored observations keep their existing score contract.
- A candidate new contract, for example `LONG_CALL_TIMING_V4`, is generated alongside it. It is only used for ranking once adopted. Adoption is a config change, not a silent default change.

## Validation controls

- **Look-ahead:** all features are causal as already computed. The test set is never used for fitting.
- **Overlap:** forward windows overlap, so the sample is not independent. Report statistics on non-overlapping samples (every 10th or 20th session) and with block bootstrap confidence intervals.
- **Survivorship:** the universe is the current eligible set, not the historical listing. Results may be optimistic. State this in every report.
- **Sample size:** a per-signal result with too few non-overlapping samples is reported as inconclusive, not as a weight.

## Components

- **Signal builder** (new, pure): reads stored features and cached bars; outputs the signal dataset. No I/O beyond reading.
- **Model fit and report** (new): fits on the training split, evaluates on the test split, and writes a validation report, using the existing `validation/` and `outcomes/` modules where they apply.
- **Score contract** (new version): computes the candidate score from the fitted weights. Used only after adoption.

## Non-goals

- No per-ticker parameters.
- No change to the universe rules, the eligibility checks, or the feature engine's calculations.
- No MACD zero-cross and no entry-timing fields.
- No order placement or execution logic.

## Testing

- Signal builder: fixture series with known answers for each graded signal, including the boundary cases.
- Split: no test-period date appears in the fit set.
- Validation report: produces the per-signal table and marks inconclusive signals.
- Score contract: the current 80-point score is unchanged for existing observations.

## Open items for the plan

- Adoption threshold for out-of-sample excess return.
- Fitting method and its regularization.
- Exact percentile and slope windows for the graded signals.
- Whether the ATR-percentile and realized-volatility variants of signal 10 both stay.
