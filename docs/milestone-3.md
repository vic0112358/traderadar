# Milestone 3 — shared technical engine

Milestone 3 is planned, not implemented. It builds on revised Milestone 2's staged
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
- ATR14/ATR%, gaps, moves relative to ATR, and realized volatility.
- 20/30-session average volume and relative volume.
- Typed per-feature results, explicit missing/invalid/warm-up states, dated and
  versioned persistent snapshots with input provenance.
- Offline `traderadar features compute`, symbol selection and JSON summaries.

SMC, strategy scores, trade recommendations, options and broker integration remain
outside this milestone. The CLI command above is planned and is not available yet.

## Decisions to settle before implementation

1. Price adjustment basis: raw, split-adjusted, or provider-total-return-adjusted.
   Derived adjusted OHLC must use a validated, documented factor consistently;
   missing factors must not cause silent raw-price fallback. Volume has its own
   policy, since dividend-adjusted price factors are not split-only volume factors.
2. EMA/RSI/ATR seed and smoothing conventions, minimum observations and warm-up.
   Include extra observations required for slopes, smoothing and crossover events.
   The generic 250-session coverage flag is not a universal warm-up guarantee.
3. Exact slope/distance-change formulas, StochRSI scale/zero-range handling,
   relative-volume baseline (including whether current volume is excluded), and
   volatility estimator/annualization.
4. Gap treatment: report exchange-session gaps explicitly; do not forward-fill
   prices, bridge gaps without a documented policy, or invent neutral outputs.
5. Default CLI selection and output schema: allow explicit calculation for any
   cached symbol and expose partial results rather than silently skipping them.

These are technical-engine decisions, not changes to Milestone 2's raw-price basic
eligibility rules. Document the selected conventions and reference fixtures before
coding the engine.

## Corrections and point-in-time integrity

Snapshot identity includes security/provider, session, feature/calculation and
adjustment versions, and input fingerprint. Computation time uses readable New York
ISO offsets. Preserve superseded observations; unchanged runs reuse results.

An appended bar can extend existing computations. A revised old bar, adjusted-close
factor, action or repaired gap must invalidate the affected suffix and recompute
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
