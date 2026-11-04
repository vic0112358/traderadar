# Milestone 3 — shared technical engine

Milestone 3 is implemented. It builds on revised Milestone 2's staged
ingestion and consumes local completed-session bars without network access.

## Three independent assessments

| Assessment | Meaning | Owner |
|---|---|---|
| Basic eligibility | Price/30-session volume and supported-type checks; unknown ETF classification is a warning | Milestone 2 |
| History readiness | General coverage, gaps, freshness and configured minimum bars (250 default) | Milestone 2 |
| Feature readiness | Valid inputs and sufficient initialization/warm-up for each particular output | Milestone 3 |

A security with recent-only history may have valid volume averages, RSI or EMA20
while EMA200 remains unavailable. A newly listed security can pass basic checks
and complete all available downloads while still lacking long-indicator history.
The engine should calculate usable outputs and explain unavailable ones. It must
not fetch deeper data, change eligibility, or silently omit all features because a
security fails a general coverage threshold. Existing deep history remains usable
when a security later fails basic eligibility.

## Deliverables

- EMA20/50/100/200, normalized 5/10-session slopes, distance and approach measures.
- RSI14 and StochRSI(14,14,3,3), K/D crosses and event age.
- MACD(12,26,9), signal line, histogram/change, signal/zero-line crosses and event age.
- ATR14/ATR%, gaps, moves relative to ATR, and realized volatility.
- 20/30-session average volume and relative volume; configurable CMF20, change and zero-cross events.
- Typed per-feature results, explicit missing/invalid/warm-up states, dated and
  versioned persistent snapshots with input provenance.
- Offline `traderadar features compute`, symbol selection and JSON summaries.

- Prior completed week/month highs/lows, causal confirmed-pivot support/resistance,
  dealing-range premium/discount/equilibrium and distances/interactions with levels.

Full SMC structure/order blocks, strategy scores, trade recommendations, options and broker integration remain
outside this milestone. The CLI commands are available after `traderadar db upgrade`.

## Calculation conventions

1. Use verified provider split-adjusted, dividend-unadjusted OHLC directly. Do not
   multiply by adjusted-close dividend factors or adjust splits twice. Volume stays
   provider-supplied, with explicit corporate-action basis warnings.
2. SMA-seed EMA, Wilder-seed RSI/ATR, and SMA-seed MACD signal smoothing. Publish
   calculable values with seed diagnostics; 5% residual seed weight defines maturity.
   Derived outputs inherit their least mature constituent.
3. Normalize EMA OLS slopes by mean EMA; keep distance slopes separate. StochRSI
   uses a 0–100 scale and explicit zero-range states. RVOL excludes the current
   observation from its baseline. Realized volatility uses sample log-return
   standard deviation with 252 daily/52 weekly annualization.
4. Missing/invalid required observations reset relevant contiguous streams. No
   price filling or gap bridging. Volume and price validity remain independent.
5. Default compute selection is active basic PASS securities; explicit symbols
   permit other cached securities, and `--all-cached` selects active cached data.
   Partial indicators and data freshness remain explicit.

These technical conventions leave Milestone 2 basic eligibility unchanged. The
implementation plan records formulas and readiness counts; offline reference
fixtures validate the chosen conventions.

## Corrections and point-in-time integrity

Snapshot identity includes security/provider, session, feature/calculation and
adjustment versions, and input fingerprint. Computation time uses readable New York
ISO offsets. Preserve superseded observations; unchanged runs reuse results.

An appended bar can extend existing computations. A revised old OHLCV bar, price-basis
policy, action or repaired gap must invalidate the affected suffix and recompute
with adequate preceding initialization context. Recursive indicators can be affected
on every later session. Compare incremental and revised runs against a full
recomputation using identical conventions. Current provider history reconstructed
today is not proof those values were available at historical signal time.

## Acceptance checks

Offline fixtures cover reference agreement, short/IPO histories, per-feature
warm-up, flat and zero-range inputs, gaps, unknown ETF warnings, idempotence,
append versus full computation, revised raw/adjusted history, corporate actions,
and retained superseded snapshots. CLI tests prove that computation does not call
providers or mutate basic eligibility merely because an indicator is unavailable.

## Implementation plan

See [the implementation plan](../plans/milestone_3_implementation.md) for the
complete metric inventory, v1 calculation decisions, per-feature seed
maturity, immutable storage, offline CLI and implementation tasks. These decisions
are implemented and validated with offline fixtures.

## Daily and weekly charts

Planned indicators support daily and weekly bars, except standalone EMA trend/location
metrics, which are daily-only. Weekly MACD retains its internal EMA smoothing. Weekly OHLCV is aggregated
offline from complete exchange weeks; indicator periods and event ages count
weeks on weekly charts. Separate timeframe snapshots and readiness are required.
Weekly output omits EMA20/50/100/200 and their slopes, distances, approach
metrics and alignment; these are excluded rather than marked unavailable. See the implementation plan for aggregation,
calendar-reference levels, annualization and CLI timeframe selection.

Confirmed calculation preferences: CMF20; five bars on each side for daily and
weekly pivots; split-adjusted prices without dividend adjustment, matching the
user’s TradingView setting. Provider OHLC basis must be validated; adjusted-close
dividend factors are not used for these features.

## Validation recorded October 11, 2026

The offline daily/weekly broad run calculated 3,420 latest snapshots for all
1,710 current basic PASS securities, as of the October 9 completed session.
No securities failed computation. 212 had at least one unavailable/undefined
feature: 186 on daily charts and 159 on weekly charts, with overlap. Reasons
include short histories, unconfirmed pivots and undefined ranges. These are
partial feature results, not ingestion errors or trade recommendations.

The full offline test suite contains 170 passing tests; Ruff, strict mypy,
distribution builds and installed-wheel CLI/migration smoke checks pass.

Premium/discount ranges use an independent 50-bar trailing swing algorithm,
while local support/resistance pivots keep five bars on each side. Weekly range
length counts weeks. Pivot candidates are distinct from order-block zones; full
order-block detection remains deferred.

## Range correction — AAPL comparison

`TECHNICAL_V1.1.0` separates 50-bar trailing dealing ranges from five-bar local
pivot candidates. Recalculated AAPL daily results as of October 9, 2026:
range low $245.51 (March 30), high $345.34 (September 22), equilibrium $295.42,
discount band $245.51–$250.50, equilibrium band $292.93–$297.92, premium band
$340.35–$345.34. These visually agree with the supplied LuxAlgo daily screenshot.
The former $335.57 equilibrium came from recent local pivots and used a different
range definition. Prior calculation snapshots remain available for audit.

Weekly AAPL has not initialized a high anchor under the 50-week swing rule;
weekly range outputs are explicitly unavailable. Local pivot and prior-period
support/resistance references remain available, separately labeled from the
order-block zones shown in LuxAlgo. The correction passes 176 offline tests,
Ruff and strict mypy checks.
