# Data model

Milestone 1 creates `securities` and Alembic's `alembic_version` metadata through
migration `0001_securities`. Migrations ship inside the package; installing a
wheel does not require the repository's migration directory. SQLite uses WAL,
a configured busy timeout, and foreign-key enforcement.

| `securities` field | Meaning |
|---|---|
| `id` | Integer primary key with SQLite AUTOINCREMENT; durable identity independent of the current symbol |
| `symbol` | Nonblank, trimmed uppercase symbol, indexed and deliberately nonunique |
| `exchange` | Optional exchange identifier |
| `asset_type` | `STOCK`, `ETF`, or `UNKNOWN` |
| `listing_status` | `ACTIVE`, `INACTIVE`, or `UNKNOWN` |
| `created_at` | ISO 8601 `America/New_York` timestamp with numeric offset |
| `updated_at` | Same timestamp convention; refreshed on ORM updates |

SQLite AUTOINCREMENT prevents deleted identity values from being reused.
Symbol normalization occurs in the model; database constraints enforce nonblank
symbols and enum domains. Symbols are not unique identity keys: ticker changes,
reuse, and multiple exchanges must not merge unrelated histories. Listing
history and identifier mappings arrive with universe ingestion.

Timestamp serialization accepts timezone-aware instants, converts to
`America/New_York`, and rejects naive datetimes. Preserve EDT (`-04:00`) and EST
(`-05:00`) offsets. Compare instants with aware datetimes, not lexical timestamp
ordering. Database timestamps are text because SQLite does not preserve timezone
offsets through a native datetime type.

No market, feature, strategy, option, watch, or paper-trade tables exist yet.
Future observations must retain source, market-as-of, collection and knowledge
timestamps, calculation/configuration versions, correction provenance, and
explicit missing/stale states. Recommendation evidence is immutable. Policy-exit
and hold-to-expiry assessments remain separate, with benchmark observations
continuing after a policy exit; actual executions never overwrite paper trades.
See the [full plan](../plans/traderadar_architecture_plan.md) and
[foundation decision](decisions/0001-foundation-boundaries.md).

## Milestone 2 market cache

Migration `0002_market_data` preserves existing security IDs and adds:

- `provider_identifiers`: stable external identities when genuinely available.
- `symbol_assignments`: dated symbol/exchange observations and identity confidence.
- `universe_membership`: current source membership and ETF classification metadata.
- `universe_membership_events`: membership activation/deactivation history.
- `daily_prices`: security/session/provider keys, raw OHLCV, adjusted close,
  dividends, splits and observation timestamp.
- `price_revisions`: prior price values retained when canonical bars change.
- `refresh_log`: requested ranges, successes/failures, row counts and earliest
  revised dates.

Nasdaq directory tickers are not stable provider IDs. Public snapshots do not
reconstruct a historical universe before collection begins. Revisions describe
when TradeRadar learned corrected values; they do not imply historical knowledge.
