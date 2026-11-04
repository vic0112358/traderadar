# Milestone 5 — Stateful opportunity monitoring

Status: implemented. See [the implementation plan](../plans/milestone_5_implementation.md).

Qualifying long-call scans automatically create independent watches for developing
and technically confirmed ticker/setup streams. Watches last seven calendar days
from discovery; repeated scans do not reset that expiry. Each watch freezes its
original thesis, invalidation level, score contract and source observation.

The monitor stores dated observations, score changes and local alerts. A fresh
completed close strictly below the original invalidation level invalidates the
watch. Strategy/feature configuration changes are reported and cannot silently redefine the original watch. Basic security/history eligibility uses current application thresholds, with its evidence saved in each observation.

Missing or stale inputs produce warnings and cannot establish confirmation
or invalidation. Expiry is measured in New York wall-clock calendar days, including
weekends and daylight-saving changes.

States are WATCHING, DEVELOPING, TECHNICAL_CONFIRMED, INVALIDATED, EXPIRED and
CLOSED. Technical confirmation means review the opportunity and relevant contracts;
it does not establish option entry readiness. An active confirmed watch can still
be invalidated or expire. Closing a watch records a terminal user decision.

The watch ID identifies a monitoring window. The candidate ID identifies the
versioned ticker/setup stream. Strategy observation IDs identify immutable signal
evidence; these identities are separate from option recommendation/trade IDs.

Alerts remain in local storage and are exposed by the CLI. Repeated scans and
restarts suppress duplicate alerts for the same watch/state. No email, desktop,
Slack or broker messages are sent. Nothing runs while the CLI is idle; cron can
invoke these commands later.

## Commands

```bash
uv run traderadar db upgrade
uv run traderadar scan long-call
uv run traderadar watch list
uv run traderadar watch add --observation-id 123 --days 7
uv run traderadar watch show WATCH_ID
uv run traderadar watch update
uv run traderadar watch alerts
uv run traderadar watch close WATCH_ID
```

Use `--format json` before the command group for machine-readable results. Watches
read cached, explicitly computed features; they never download prices, compute
missing features or invoke an LLM. Run normal ingestion and feature computation
before scans when data are stale. Historical reconstructed scans do not
automatically start contemporary watches. Manual add still requires a valid,
causally available persisted strategy observation.

The underlying outcome ledger and offline option paper ledger remain independent
of watch state. A watch is not a simulated position, and closing or expiring a
watch does not manufacture a trading outcome.

## Validation

417 tests pass, including lifecycle, chronological corrections, feature-contract drift,
DST expiry, migration retention, CLI errors and no-network behavior. Ruff, strict
mypy and package builds pass. The workspace database is at migration0009; a local
pre-upgrade backup is retained under `.traderadar/`. Existing historical scans do
not automatically become new watches.
