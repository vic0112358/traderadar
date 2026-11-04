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
   and separate hold-to-expiry results. Resolve the Claude Desktop / Robinhood MCP
   observation bridge at this stage.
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
in the implementation plan. Milestone 4 technical screening is implemented; Milestone 5 monitoring is next. Generic history READY does not certify every indicator.
