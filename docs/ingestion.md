# Universe, ingestion and cache

Milestone 2 ingests the broad US-listed stock/ETF universe before screening
eligibility. Price/volume filters do not delete securities or cached history.
Nasdaq Trader directory snapshots provide current listing evidence, not a
survivorship-free historical universe or definitive corporate identity.

## Operating commands

Run from the project root:

```bash
uv run traderadar db upgrade
uv run traderadar universe update
uv run traderadar data sync
uv run traderadar data sync --symbol AAPL --symbol SPY
uv run traderadar data sync --reconcile
uv run traderadar --format json cache status
```

`universe update` and `data sync` use network providers. Tests use injected
providers and offline fixtures. Existing databases need an explicit upgrade;
normal ingestion commands do not silently migrate an outdated database.

## Defaults and provenance

Initial history is two years where available. Incremental requests overlap ten
calendar days, with deeper reconciliation every thirty days. Successful fresh
observations have a one-hour refresh TTL. Requests are batched by fifty symbols,
with three attempts and bounded exponential backoff. Settings use the existing
YAML/environment precedence and validation.

Raw OHLCV is separate from provider adjusted close. Dividends and splits are
retained with observations; missing adjustment values remain missing. No adjusted
OHLC series is invented. Feature adjustment policy is a Milestone 3 decision.
Revisions retain prior values and identify the earliest revised session.
Historical provider data fetched today is not evidence it was known historically.

New York ISO timestamps include the applicable EDT/EST offset. Session dates are
exchange-local dates. Completed sessions follow the XNYS calendar, including
holidays and early closes. Current incomplete bars are not accepted as completed
history. Provider timezone/cookie cache files stay inside the configured local
data directory.

## Identity and failure boundaries

Directory symbols are not permanent company identifiers. Stable provider IDs,
when supplied, can link a confirmed ticker change; ambiguous identities must not
silently merge. Disappearance from a complete snapshot closes membership, but
incomplete/suspicious snapshots must not trigger mass removal. Historical symbol
reuse without authoritative identity evidence remains an explicit limitation.

Each symbol's validated writes commit independently. Failed symbols retain prior
prices and retry on subsequent runs. A provider response that omits a ticker is
not a successful empty download. Freshness, coverage and last failures are
reported independently; a successful HTTP response alone is not proof of fresh
prices. Short history, unresolved ETF classification and missing data remain
visible. Resumed runs use committed observations and refresh logs rather than a
volatile in-memory queue.

Provider references: [Nasdaq directory definitions](https://www.nasdaqtrader.com/trader.aspx?id=symboldirdefs)
and [yfinance download contract](https://ranaroussi.github.io/yfinance/reference/api/yfinance.download.html).

Live validation (October 11, 2026): universe update returned 11,375 securities;
AAPL and SPY each cached 502 daily observations from October 9, 2024 through
October 9, 2026. A repeated sync skipped both symbols. New directory exchange
codes are preserved as `NASDAQ_DIRECTORY:<code>` until a verified venue mapping
is available. SPY's prices were fresh and gap-free, but screening eligibility
remained unknown because this listing source did not confirm leverage/inverse
classification. Other securities remained unpriced because only AAPL/SPY were
selected for this live test.
