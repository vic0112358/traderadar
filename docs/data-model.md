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

Milestone 1 alone has no market tables; Milestone 2 adds the cache described below.
Feature, strategy, option, watch, and paper-trade tables remain deferred.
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

## Staged ingestion persistence

Migration `0003_staged_ingestion` preserves existing security IDs and price
observations, including previously downloaded AAPL/SPY history. It adds a stage
to `refresh_log` so recent and deep requests have independent freshness, failures,
retry cooldowns and reconciliation state. Existing logs default to deep.

`eligibility_assessments` retains provider/security, rule version, input/rule
fingerprint, PASS/FAIL/UNKNOWN status, reasons, warnings, assessment timestamp
and expected completed session. Identical facts, rules and expected session do
not produce duplicate assessments. Sync writes these records; cache status is
read-only and computes current labels.

Basic eligibility is separate from nested history readiness, which reports
completed bars, coverage bounds, gaps, freshness, deep request attempts/successes
and the configured history minimum. Existing deeper observations remain retained
even when basic eligibility fails or is unknown. All timestamps retain the New
York ISO-offset convention above.

## Milestone 3 feature snapshots

Migration `0004_feature_snapshots` adds immutable `feature_snapshots` observations:

- Security FK, provider, timeframe (`1d`/`1w`) and completed-bar date.
- Calculation version, configuration and input fingerprints.
- Readable New York computed-at timestamp and complete JSON payload.

The payload holds values, per-feature status/reasons/warnings/seed diagnostics,
adjustment version, source observation time, segment/weekly provenance and the
reconstructed-history label. Uniqueness spans security/provider/timeframe/date/
version/configuration/input fingerprints. Corrections add observations instead
of overwriting prior evidence; returning to an earlier input fingerprint reuses
that observation. Status resolves the matching current dependency fingerprint.

Default runs persist latest daily/weekly results. `--since` additionally persists
historical completed bars. Existing materialized dates are rechecked on corrections
using full initialization context. Daily and weekly results coexist.

## Milestone 4 strategy evidence

Migration `0005_strategy_observations` adds:

- `strategy_candidates`: stable UUID5 stream identities keyed by security,
  profile, exact setup, strategy version and configuration fingerprint.
- `strategy_observations`: immutable per-session assessments referencing exact
  daily/optional weekly feature rows, dependency/outcome fingerprints, observed-at
  New York timestamps, state and reconstructed flag. Payloads freeze score
  components, eligibility/context, confirmation, target and invalidation evidence.

A candidate stream is not a unique trade or pullback episode. Repeated identical
scans reuse observations; corrections and outcome changes add rows. Unavailable
assessments may lack a daily feature FK. Technical evidence is never overwritten
or deleted when the current setup fails. Foreign keys preserve evidence links.
`--limit` filters displayed ranked groups, never evaluated/persisted assessments.
