# Universe, ingestion and cache

Milestone 2 retains the broad US-listed stock/ETF universe and refreshes recent
coverage before assessing basic eligibility. Only passing securities normally
receive deep history. Price/volume filters never delete securities or history.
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
uv run traderadar data sync --deep --symbol AAPL
uv run traderadar --format json cache status
```

`universe update` and `data sync` use network providers. Tests use injected
providers and offline fixtures. Existing databases need an explicit upgrade;
normal ingestion commands do not silently migrate an outdated database.

## Defaults and provenance

Normal sync requests a recent window for every selected active security: 90
calendar days by default, extending at most to 180 days when recent observations
are insufficient. It then reassesses basic eligibility and requests two years of
history where available for PASS securities. FAIL and UNKNOWN securities keep
recent coverage and can be promoted after later refreshes or rule changes.
Existing deeper bars are retained and reused.

Incremental requests overlap ten calendar days; deep reconciliation is due every
thirty days. `--reconcile` rechecks deep history only for PASS securities or
explicit overrides. `--deep --symbol SYMBOL` bypasses basic eligibility for
investigation; `--deep` without selected symbols is rejected. Successful fresh
observations have a one-hour refresh TTL tracked separately for recent and deep
stages. Requests are batched by fifty symbols, with three attempts and bounded
exponential backoff. Settings use the existing YAML/environment precedence and
validation.

## Basic eligibility and history readiness

Basic eligibility is PASS, FAIL or UNKNOWN with reasons, warnings, assessment
time, rule version and an input/rule fingerprint. Defaults require an active
supported stock/ETF, latest raw close strictly above $10, and average volume
strictly above 1M over the last 30 completed exchange sessions. Required recent
sessions must be present and current. Known disqualifying facts produce FAIL;
otherwise missing price, volume or recent sessions produce UNKNOWN. Confirmed
leveraged/inverse ETFs fail when exclusion is enabled. Unknown ETF classification
is a warning and permits PASS when the other checks pass. No deep download is
required to establish basic eligibility.

Cache status separately reports nested history readiness: completed-bar count,
coverage start/end, gaps, freshness, deep-request attempted/successful, and the
configured minimum-history requirement. Its default is 250 sessions, independently
configurable from the 30-session basic check. READY requires sufficient completed,
gap-free, fresh coverage; MISSING, INCOMPLETE and STALE remain explicit. A
successful two-year request for a recent IPO can still be INCOMPLETE. This is a
general coverage indicator; Milestone 3 defines indicator-specific warm-up rules.
Deprecated flat eligibility fields, if exposed, alias basic eligibility only.

Cache status is read-only and computes current labels; sync persists versioned
assessments without duplicating identical facts, rules and expected sessions.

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
prices and retry on subsequent runs. Stage-aware refresh logs isolate recent and
deep freshness, failures, cooldowns and reconciliation; legacy logs are classified
as deep. Recent-only failures do not block successful symbols. A provider response that omits a ticker is
not a successful empty download. Freshness, coverage and last failures are
reported independently; a successful HTTP response alone is not proof of fresh
prices. Short history, unresolved ETF classification and missing data remain
visible. Resumed runs use committed observations and refresh logs rather than a
volatile in-memory queue.

Provider references: [Nasdaq directory definitions](https://www.nasdaqtrader.com/trader.aspx?id=symboldirdefs)
and [yfinance download contract](https://ranaroussi.github.io/yfinance/reference/api/yfinance.download.html).

Historical live validation of the prior broad-deep behavior (October 11, 2026): universe update returned 11,375 securities;
AAPL and SPY each cached 502 daily observations from October 9, 2024 through
October 9, 2026. A repeated sync skipped both symbols. New directory exchange
codes are preserved as `NASDAQ_DIRECTORY:<code>` until a verified venue mapping
is available. SPY's prices were fresh and gap-free, but screening eligibility
remained unknown because this listing source did not confirm leverage/inverse
classification. Other securities remained unpriced because only AAPL/SPY were
selected for this live test. These observations predate staged ingestion; the
prior unknown-ETF eligibility behavior is superseded by the warning-only rule
above. Existing AAPL/SPY observations and security IDs remain preserved.


## Early long-call availability gate

Normal data sync now refreshes cached long-dated call eligibility after basic
price/volume PASS and before deep history. Only PASS proceeds; FAIL/UNKNOWN retain
universe membership and recent data. `--generic` is explicit other-strategy history;
`--deep --symbol` preserves the diagnostic download override. Indicator/scanner
consumers never fetch options implicitly. See [the gate specification](long-dated-eligibility.md).
