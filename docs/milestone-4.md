# Milestone 4 — EMA pullback strategy and underlying scan

Status: implemented. This scope follows
[the detailed long-call strategy](../plans/long_call_strategy.md).

## Added tactical profile from strategy section 15

The implementation plan now adds four independent tactical technical setups:
**Volume Breakout**, **First EMA50 Bounce**, **EMA100 Bounce** and **EMA200 Bounce**, alongside core EMA20/EMA50
pullbacks. Use stable profile/setup IDs so section 11 and section 15 A/B labels
cannot collide. Shared saved context supplies causal retest episodes and prior
momentum/target evidence; underlying thesis drafts preserve target/invalidation
provenance and explicitly unknown timing. Core and tactical rankings remain
separate score-contract groups.

Recovery/overreaction and event-driven rumor setups remain deferred until news
intelligence. Scenario options pricing and premium-loss-budget position sizing
belong to Milestone 6; tactical profiles do not inherit mandatory core DTE/delta
ranges. Detailed proposed defaults and tests are in the implementation plan.

## Core setup families

| Family | Milestone 4 treatment |
|---|---|
| A — EMA20 Pullback | Implement shallow pullbacks toward rising EMA20 |
| B — EMA50 Pullback | Implement deeper pullbacks toward rising EMA50 with stabilization evidence |
| C — Shock Recovery | Deferred until retrieved news and LLM sentiment/materiality analysis are available |

Recovery and event-driven setups must not run as a core/tactical fallback, acquire a score, or appear as an actionable
recovery candidate in this milestone. Later shock detection remains independent
of bullish EMA filters; a large decline alone cannot establish a recovery thesis.
News/catalyst intelligence is Milestone 8; recovery screening follows in Milestone 9.

## Inputs and selection

- Consume local Milestone 3 daily feature snapshots, with explicit feature,
  calculation and price-basis versions. The current basis is split-adjusted,
  dividend-unadjusted OHLC. The strategy never downloads data or invokes an LLM.
- Default to active basic PASS stocks/ETFs, using current computed eligibility;
  do not hard-code the universe size from the strategy document. Explicit symbol
  requests still report failing eligibility rather than silently bypassing it.
- Require fresh, current dependency fingerprints and the particular daily
  indicators needed by each setup. Generic history READY alone is insufficient.
  Missing/stale/outdated features produce explained NOT_EVALUABLE results.
- Daily EMA20/50/100/200, normalized slopes, EMA distance/approach, RSI14,
  StochRSI K/D/events, ATR, volume/RVOL, MACD and CMF are available inputs.
  Long-EMA seed sensitivity must remain visible; establish its treatment in the
  scoring configuration rather than interpreting seeded values as fully mature.
- Optional weekly RSI/MACD/CMF/volatility and range context may accompany results.
  Weekly standalone EMA metrics do not exist and must never be required.

## A/B evaluation

A assesses distance to EMA20 (preferred ±3%), its five-session slope, approach
from above, and support/early-reversal evidence. B assesses distance to EMA50
(preferred ±5%), its five/ten-session slopes and stabilization after a deeper
pullback. Record bullish trend alignment and EMA100/200 slopes as preferences.
Price above EMA50/200 is not a universal hard gate; proximity and momentum
preferences are not automatic exclusions either. Define configuration-driven
family membership separately from the ranking preferences before implementation.

Use StochRSI(14,14,3,3): oversold K/D, bullish cross with its event-time location,
recovery above 20, developing momentum, and overbought/bearish warnings. Preserve
cross age and chronology; today's oscillator location must not be mistaken for
the location of an earlier crossover. Do not infer an unpersisted event fact.

ATR, price/volume behavior and optional MACD/CMF provide additional explained
technical context. Local pivot/prior-period reference candidates and 50-bar
trailing premium/discount ranges are available. They are not order blocks, BOS,
CHoCH or order blocks by themselves. The timing revision adds causal BOS/CHoCH,
equal highs/lows and sweep/reclaim evidence from confirmed pivots, independently
on daily and weekly bars. Order blocks/FVG and news remain deferred.

Evaluate A and B independently. A symbol can have both family results; rank
symbol/family pairs and retain their distinct target EMA, evidence and missing
conditions, rather than arbitrarily assigning one setup.

## Scores and result states

The current timing-heavy contract has80 available technical points: SMC20,
entry freshness20, EMA location15, trend10, momentum10 and participation5.
News20 remains deferred. Persist earned points, available maximum, coverage,
normalized technical score and per-component evidence. Historical75-point
observations retain their original version and evidence.

Freshness measures sessions and ATR movement since the first price reversal;
a subsequent closer-to-EMA day does not reset that clock. Default fresh reversals
are at most2 completed sessions old and at most1 ATR above confirmation price.
Older/extended rebounds remain DEVELOPING watch candidates, not technical
confirmations. Rank phase first, then confirmation, coverage and normalized score
within each score contract. MACD/CMF remain context without extra points.

Missing evidence stays unknown. These engineering weights and age thresholds
are uncalibrated; they do not establish predictive profitability.

Use states such as NOT_EVALUABLE, NO_SETUP, DEVELOPING and TECHNICAL_CONFIRMATION.
A technical confirmation is not ENTRY READY for an actual call purchase: news,
earnings/event risk, fundamentals, contract pricing and option quality remain
unassessed. Numerical family rules, component curves, trigger age and technical
invalidation conventions are documented in the implementation plan; the
strategy's illustrative score bands are not backtested thresholds.

## Deliverables

1. Typed strategy interface, core A/B and tactical breakout/first-bounce evaluators and validated versioned configuration.
2. Offline `traderadar scan long-call`, repeated `--symbol`, JSON and concise text
   output. Commands are available after database upgrade and current feature computation.
3. Explainable ranking with family, target EMA, distances/slopes, momentum/event
   facts, data quality, score coverage, warnings, missing confirmations and a
   technical thesis/invalidation description. No fabricated option contract.
4. Immutable scan observations with a stable candidate ID, security ID, family,
   signal session, observed-at New York timestamp, strategy/configuration versions,
   exact feature snapshot references and evidence. One candidate remains
   identifiable across repeated observations; define identity/deduplication rules
   before implementation. Historical reconstructions stay labeled reconstructed.
5. Offline fixtures for A/B, mixed histories and audit behavior; documentation
   distinguishing underlying screening from the later call-selection stage.

## Later milestone boundaries

- Milestone 5: seven-calendar-day watches, daily observations, transitions and
  deduplicated alerts. M4 can expose watch-worthy results without creating the
  monitoring engine or scheduling runs.
- Milestone 6: farthest available viable expiry calls, preferably at least two years, delta preference 0.60–0.75, live option
  observations and separate Option Quality Score. The DTE/delta preference is
  retained as future selection context, not evaluated from stock-price data.
- Milestone 7: profitability/growth, fundamental quality and fair-value ensemble.
- Milestone 8: full SMC, retrieved public news and provenance-preserving local
  LLM sentiment/materiality/risk interpretation.
- Milestone 9: C — Shock Recovery with those news prerequisites, stabilization
  and reversal evidence; independent broad shock radar and outcome research.

## Acceptance

Tests prove no provider/LLM calls, no C-family output, independent A/B evaluations,
no universal price-above-EMA gate, clear feature readiness/freshness/seed warnings,
causal crossover evidence, honest incomplete scores, deterministic ranking,
restart-safe identities and immutable evidence on corrections. Daily and optional
weekly inputs respect their timeframe contracts. All runtime storage remains in
project subfolders; no Library access. Implementation uses versioned engineering defaults; calibration remains future work.

## Code implementation plan

See [Milestone 4 implementation plan](../plans/milestone_4_implementation.md)
for proposed scoring defaults, event-time evidence, candidate identities, schema,
module interfaces and five implementation tasks. These numerical defaults are
provisional, versioned and implemented; outcome calibration remains future work.

EMA100/EMA200 bounce evaluation is daily-only and target-specific. First-retest
status is evidence, not a mandatory gate for these two families. Missing long-EMA
history affects only that family; other setups remain evaluable.

## Implemented behavior

Six setups are available through `scan long-call`, grouped by profile and score
contract. Version LONG_CALL_TIMING_V2 uses80 technical points and reserves20
for unavailable news. Shared TECHNICAL_V1.3.1 features persist causal SMC,
first reversal clocks and historical
crossover facts and dated EMA50/100/200 advance/retest context. Old snapshots must
be explicitly recomputed; scanner never fills missing evidence. Core membership
and technical confirmations follow the implementation plan's numerical rules.

Observations preserve source fingerprints, eligibility and exact feature links.
New input or outcome evidence produces an audit row; repeated inputs reuse it.
AAPL/SPY were refreshed and tested against the October12,2026 completed session;
all12 setup assessments were NO_SETUP, with no operational errors. This is a
scanner behavior check, not an evaluation of trading profitability.

## Validation

The original milestone suite had242 passing tests, with Ruff, strict mypy, builds and
installed-wheel migration/CLI smoke checks passing. October12 AAPL/SPY results
were repeated unchanged:12 observations reused and none duplicated.

A separate reconstructed October9 validation used1,710 cached securities and
all six setups (10,260 assessments):61 TECHNICAL_CONFIRMATION,1,324 DEVELOPING,
8,232 NO_SETUP and643 NOT_EVALUABLE, with zero operational errors. These are
reconstructed technical classifications observed on October13, not current
broad-market rankings, historical decision-time evidence or profitability tests.
Only AAPL/SPY were refreshed for the current-session smoke test; other local
securities still need normal data refresh before current scanning.

Repeating the reconstructed broad scan reused all10,260 observations with zero
new rows or operational errors. Current AAPL/SPY repetition likewise reused all12.

The timing revision passes270 tests, Ruff and strict mypy (49 source files),
and source/wheel builds. Daily/weekly causal replay, fresh versus extended
reversals, separate pullback episodes and historical target invariance are covered.

October12 cached-universe timing scan:1,707 symbols,10,242 assessments,
27 technical confirmations and775 developing candidates; no operational errors.
The20 distinct-symbol shortlist contains only EARLY_REVERSAL phases. These counts
describe technical screening, not realized trading outcomes.


## Current revision:52-week gate, RSI/MACD and Bollinger

LONG_CALL_TIMING_V3 / TECHNICAL_V1.4.1 supersedes the prior timing contract for
new scans, preserving historical observations. After prior filters, complete
52-week daily history and drawdown below40% are required; failed/unknown gates
cannot produce ranked recommendations. Gate evidence includes window, high/date,
close, drawdown and reasons.

Momentum10 =StochRSI5 +RSI2 +MACD3. Pullback location15 =EMA proximity6,
approach2, aboveEMA2 +BB5 (lowerhalf1, datedlowerband rejection2, subsequent
bullish follow-through2). Breakouts retain their existing15-point location
and setup-specific StochRSI5; daily RSI/MACD are shared. Weekly calculations
provide context, without duplicating scorepoints or adding weeklyEMA.
Timing/SMC remain20 each, trend10 and participation5; news20 deferred.

V3 validation:318 tests passed, Ruff and strict mypy passed (51 source files),
source/wheel builds passed, and installed-wheel import/default smoke passed.

V3 same-session comparison (October12,2026):1,707 symbols;52-weekgate PASS1,379,
FAIL267, UNKNOWN61.10,242 assessments yielded688 qualifying setups across472 symbols
and26 technical confirmations, without operational errors. Revised shortlist artifacts:
`.traderadar/top20-setups.{md,json,csv}` and `.traderadar/top20-score-components.csv`.
This compares scoring changes against the previous cachedsession; October13 prices
were not fetched. All20 shortlisted results are EARLY_REVERSAL with full available coverage.


Freshness-adjusted ranking (FRESHNESS_MULTIPLIER_V1): retain the original
technical score out of80. With default category weights, quality=100 times
nonfreshness earned points/60; ranking=quality times(0.40+0.60 times freshness/20).
Actual category maxima support configured weights. Ranking is unavailable for
incomplete component evidence; phase, confirmation and coverage remain ordering
priorities. This changes ordering, not setup detection or historical observations.
The top20 summary CSV exposes original points, new ranking out of100 and old rank;
component exports retain categories. Ranking values are not success probabilities.
