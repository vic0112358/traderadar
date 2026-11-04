# Milestone 2 implementation

Scope: broad US stock/ETF listings, stable conservative identity, raw daily OHLCV with explicit adjusted-close provenance, incremental cached sync, calendar-aware freshness and partial-failure recovery. No options/strategy/scheduling implementation. User approved proceeding with broad ingestion; eligibility filters never delete market history.

1. Storage: migrate existing security identities, add provider/symbol/membership history, prices/revisions/actions and refresh metadata; transactional idempotent writes and conservative incomplete-list protection.
2. Providers: typed validated contracts, Nasdaq Trader listings, yfinance batches and NYSE completed-session calendar; local provider caches and offline fixture tests.
3. Orchestration: two-year bootstrap, 10-calendar-day overlap, 30-day reconciliation, bounded retries and failed-symbol recovery; preserve cached data and expose explicit missing/stale status.
4. CLI/config/docs: universe update, data sync, cache status, JSON, validated configurable settings, documentation and installed migration checks.
5. Validation: offline targeted tests, Ruff, strict mypy, locked sync, migration preservation and wheel smoke. Live network downloads are opt-in and not part of CI.

Initial adjustment convention: canonical raw OHLCV plus provider adjusted close; no invented adjusted OHLC or feature calculations. Derived adjustment and future indicators must state their policy. US exchange completed sessions use XNYS calendar as common stock/ETF daily-session calendar.

## Completion

All scoped components implemented. Validation: 91 offline tests passed; Ruff,
strict mypy (20 modules), locked offline sync, source/wheel build, and installed
wheel CLI/migration/cache smoke passed. Local database upgraded to
0002_market_data; no live universe/price downloads performed.

Final review fixes: older cached gaps bypass cooldown and expand incremental
request coverage; repository prices require positive finite values; Nasdaq ticker
strings are never treated as stable company IDs; short-duration bond names do not
imply inverse/leverage status. Configurable eligibility leaves broad ingestion
intact. Public listing snapshots remain unable to prove all ticker reuse or
reconstruct precollection membership; unknown classifications stay explicit.
