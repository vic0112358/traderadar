# Early long-dated call eligibility

The default long-call pipeline is now:

**Universe → recent prices/basic price and stock-volume eligibility → long-dated call gate → deep history → indicators → setup scoring → Robinhood verification.**

Normal `data sync` refreshes the option gate after basic eligibility and before deep
history. Default `features compute` and `scan long-call` read cached gate evidence
only. Existing full history or features do not bypass it, and explicit symbols
receive explained skips/NOT_EVALUABLE results when blocked. Broad universe membership,
basic eligibility and prior reports remain intact.

## Defaults

| Rule | Policy |
|---|---|
| Minimum maturity | Strictly greater than365 calendar days |
| Preferred maturity | Farthest observed qualifying expiry, ideally at least two calendar years |
| Per-contract open interest | At least100 |
| Coarse strike relevance | Strike between0.50 and1.25 times cached underlying close |
| Daily option volume | Retained; zero volume is not a failure; missing is unknown |
| Quote fields | Retained as diagnostics, not executable prices |
| Expiration inventory TTL | Seven days |
| Chain/OI TTL |24 hours |
| UNKNOWN retry delay |15 minutes |
| Expirations inspected per refresh | Up to4, longest first; stop when a qualifying contract is found |

These are configurable engineering filters. The broad strike window is not a delta
estimate; actual delta, pricing, liquidity and events still require M6 assessment
and the Robinhood observation bridge. A smaller qualifying maturity is labelled
when no observed qualifying contract reaches the preferred two-year horizon.

PASS means an observed relevant long-dated call meets the preliminary OI rule.
FAIL means the observed evidence establishes no qualifying expiration or insufficient
OI across the checked complete chains. UNKNOWN covers missing, stale, failed,
malformed or incomplete evidence, including empty Yahoo responses. Missing OI is
never zero. A limit that leaves qualifying expirations uninspected cannot prove FAIL.
A PASS may retain incomplete-coverage warnings when a suitable contract is known
but farther chain coverage is unresolved.

## Commands

```bash
# Normal pipeline: refresh basic prices, option eligibility, then eligible deep history.
uv run traderadar data sync
uv run traderadar features compute --timeframe both
uv run traderadar scan long-call --weekly-context

# Explicit option-cache refresh or offline inspection.
uv run traderadar options eligibility update --symbol AAPL --symbol SPY
uv run traderadar options eligibility status --symbol AAPL
uv run traderadar --format json options eligibility status
uv run traderadar options eligibility update --symbol AAPL --force
```

Without symbols, eligibility update/status select currently basic-PASS securities.
An explicit symbol permits inspecting its gate independently of basic eligibility.
Refresh uses current acquisition timestamps; status supports an aware `--asof`
cutoff and never makes Yahoo calls. Uncached securities are UNKNOWN until refreshed.
Policy changes invalidate cached PASS until reassessment.

## Generic/research access

```bash
uv run traderadar data sync --generic
uv run traderadar data sync --deep --symbol SPY
uv run traderadar features compute --all-cached --timeframe both
```

`--generic` retains the shared history pipeline for other strategies without this
long-call option gate. Forced deep downloads remain an explicit history override
and report the bypass. `--all-cached` is explicit unfiltered feature research.
Neither override bypasses the production long-call scanner's option eligibility.
Shared Python services accept an optional injected gate for generic research; all
normal CLI long-call and watch-update paths inject it.

## Configuration and audit

Set `long_dated_options` in the existing YAML configuration, or use
`TRADERADAR_LONG_DATED_OPTIONS` containing a JSON object. Settings include
`min_days`, `min_open_interest`, strike-ratio bounds, TTLs, retry delay and
`max_expiries`. Defaults are in the packaged/sample config.

Evidence is append-only in existing `option_evidence` records, with policy hashes,
source references, actual New York acquisition timestamps, expiration inventory,
inspected chains and decision reasons. Raw bounded artifacts and all Yahoo caches
stay under the project-local options eligibility directory. No Library access,
new schema migration, broker connection, orders or scheduler is introduced.

Previous technical-only shortlist artifacts were generated before this gate and
are not retroactively validated by it. New normal scans use the cached gate and
freeze its evidence in each strategy observation. A raw technical confirmation
still does not establish an actionable option entry.


## Implementation validation

Implemented October22,2026. Validation passed:489 tests, Ruff, strict mypy, source/wheel builds and an installed-wheel CLI smoke test. Bounded live Yahoo lookups for AAPL, DDOG and SVIX returned eligible long-dated call evidence. This does not certify executable liquidity or a recommended contract.

The full universe has not yet been refreshed through this gate, and previous rankings have not been regenerated. Normal data sync populates eligibility before deep history; subsequent feature and long-call scans enforce the cached results.
