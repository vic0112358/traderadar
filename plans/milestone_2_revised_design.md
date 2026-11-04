# Revised Milestone 2: staged ingestion

Approved outcome: retain a broad universe and recent coverage, download deep
history for securities passing basic checks, and report history readiness
independently. Unknown ETF leverage/inverse classification does not block deep
history when the price, volume and recent-data checks pass.

## Basic eligibility

Versioned assessment: PASS, FAIL or UNKNOWN, reasons, warnings, assessment time
and input/rule fingerprint. Evaluate active supported stocks/ETFs using the last
30 completed exchange sessions, latest raw close > configurable $10 and average
volume > configurable 1M. Required recent sessions must be present and current.
Known disqualifying facts produce FAIL; otherwise missing price/volume/history
produce UNKNOWN. Confirmed leveraged/inverse ETFs fail when exclusion is enabled;
unknown classification is a warning and allows PASS. Eligibility never requires
a deep download and never deletes history.

## Staged downloads

Normal sync obtains a recent window for all selected active securities (default
90 calendar days), extending at most to 180 days when recent data is insufficient.
Reassess after refresh or changed rules. PASS then obtains two-year history where
available. FAIL/UNKNOWN keeps recent coverage; each normal run can reassess and
promote newly qualifying securities. Existing deeper bars stay retained and are
reused. Stage-aware logs isolate freshness/failure/reconciliation between recent
and deep work, including legacy logs classified as deep. Bounded retries, batches,
revision auditing, incomplete-bar exclusion and older-gap recovery remain.

Explicit `data sync --deep --symbol SYMBOL` bypasses eligibility for investigation;
require symbol selection to avoid accidental whole-universe forced deep downloads.
`--reconcile` rechecks deep history only for passing/explicitly overridden symbols.
Recent-only failures retry without blocking successful symbols.

## History coverage and readiness

Report basic eligibility separately from nested history readiness: completed-bar
count, coverage start/end, gaps, freshness, deep-request attempted/successful and
minimum-history requirement (default 250 sessions, configurable). READY requires
sufficient completed gap-free fresh coverage; MISSING, INCOMPLETE and STALE remain
explicit. A successful two-year request for a recent IPO is not proof of two-year
coverage. Milestone 3 defines exact indicator warm-up requirements; this threshold
is a general coverage indicator, not indicator certification.

## Persistence and compatibility

Add migration 0003_staged_ingestion: refresh_log stage with legacy default deep;
eligibility_assessments stores provider/security, version, fingerprint, status,
reasons/warnings, assessed_at and expected session. Preserve existing AAPL/SPY data
and IDs. Do not create duplicate assessments for identical facts/rules/session.
All timestamps remain New York ISO offsets; all runtime artifacts remain local.
Cache status is read-only and computes current labels (stored assessments are
written only during sync). Deprecated flat eligibility fields may remain aliases
of basic eligibility, documented explicitly.

## Validation

Offline tests: failing securities only request recent data; passing securities
get recent then deep; unknown ETF classification permits deep; missing observations
remain UNKNOWN; confirmed leveraged ETFs do not get deep; fail-to-pass promotion;
stage retries/restart/cooldown; changes in rules; IPO insufficient readiness;
manual overrides; migrations retain existing records. Ruff, mypy, full offline
suite, installed-wheel migration/CLI smoke. No broad live download required.

## Implementation and validation

Implemented with migration 0003_staged_ingestion, stage-aware logs and immutable
eligibility snapshots. Validation: 108 offline tests, Ruff, strict mypy, locked
sync, distribution build and installed-wheel migration/status smoke passed.
Existing AAPL/SPY sync reused cached data without downloads and persisted PASS
assessments; all 1,004 price bars remained. AAPL/SPY both report READY; SPY retains
its unresolved-classification warning. Broad recent/deep live downloads were not
run as part of this revision.
