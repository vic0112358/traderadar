# Roadmap

Milestone 1 provides the offline package, configuration, CLI, migrated SQLite
security identities, tests, and CI. Future modules are introduced as needed.

1. **Universe and cache:** listings, batched OHLCV ingestion, safe incremental
   updates, freshness, and partial-failure recovery.
2. **Shared technical engine (Milestone 3):** offline cached-bar computation,
   per-feature readiness independent of basic eligibility and general history
   readiness, available short-window outputs for recent-only securities, versioned
   snapshots, adjustment/warm-up contracts, and revision-aware recomputation.
   See [revised scope](milestone-3.md).
3. **Long-call screening:** typed strategy contracts, distinct scores, explainable
   ranking for EMA20/EMA50 pullbacks (A/B), and immutable signal-time evidence.
   C — Shock Recovery is deferred until news/LLM intelligence is available.
   See [Milestone 4 scope](milestone-4.md).
4. **Opportunity monitoring:** seven-calendar-day watches, persistent observations,
   entry readiness, invalidation, expiry, and deduplicated alerts.
5. **Options and PCS:** reusable option analytics and liquidity checks; begin
   paper-trade tracking with exact recommendation contracts, recommended exits,
   and separate hold-to-expiry results. Use the implemented Claude Desktop / Robinhood MCP file bridge; external
   producer setup remains user-managed. See [Milestone6](milestone-6.md).
6. **Fundamentals and valuation:** provenance, missing inputs, sector treatment,
   fair-value ranges and confidence.
7. **SMC and catalysts:** causal signal timing, public news, optional local Ollama.
8. **Shock radar and outcomes:** independent shock detection, C — Shock Recovery with news/LLM prerequisites, recovery monitoring,
   strategy-specific research and chronological validation.

See the [full plan](../plans/traderadar_architecture_plan.md) for acceptance
criteria. AI-assisted tuning requires adequate completed outcomes and
out-of-sample evidence; elapsed time alone does not authorize tuning. Scheduling
and cron remain deferred.

Milestone 2 implementation: see [ingestion](ingestion.md) for completed universe,
cache and failure-recovery behavior. Milestone 3 is implemented;
its daily/weekly inputs, initialization and warm-up conventions are documented
in the implementation plan. Milestone 4 technical screening is implemented; Milestone 5 monitoring is implemented; see [its scope and commands](milestone-5.md). Generic history READY does not certify every indicator.

Implemented: [Milestone4 SMC/timing revision](../plans/milestone_4_smc_timing_revision.md),
bringing causal structure/sweep signals and entry freshness forward before
monitoring. News/LLM interpretation, recovery setups and full order-block/FVG
analytics remain later work. New scans use80 technical points and phase-first
ranking; historical75-point observations remain preserved. Automatic seven-day monitoring is implemented in Milestone 5.

Milestone4 revision V3 adds the post-filter52-week drawdown gate and
StochRSI/RSI/MACD momentum with Bollinger pullback location scoring.


## Planned quant research program

See the [implementation program](../plans/quant_research_implementation_plan.md)
and its seven detailed workstream plans. This is a documentation/design update,
not an implementation or production scoring change.

Execution order: reproducible reports and M2 data-quality hardening; an underlying
outcome ledger brought forward into M5; independent shadow studies for trade
geometry/timing, relative strength/regimes and SMC sequences; M6 contract economics;
then diversified shortlist and later calibrated learning. Keep M9's broader
strategy research and shock/recovery work deferred. Option outcomes still require
exact contracts and valid quotes; do not fabricate historical option performance.

The current technical80-point and freshness-adjusted ranking contracts remain
controls until a registered comparison supports promoting a new version.
