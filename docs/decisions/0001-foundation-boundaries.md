# 0001 — Local foundation and historical integrity

Status: accepted for Milestone 1.

- Use Python 3.12+, uv, a `src` package, Typer, SQLAlchemy, and Alembic. Keep
  dependencies limited to functionality that exists.
- Default runtime configuration, SQLite files, logs, cache, and reports to
  `<project-root>/.traderadar/`; permit configured subfolders elsewhere beneath
  the selected project root. Reject paths outside it. Do not use `~/Library` or other implicit
  per-user application-data locations. Package defaults and migrations ship in
  the wheel.
- Resolve defaults < YAML < `TRADERADAR_` environment variables < CLI overrides.
  Validate configuration before filesystem/database work; surface useful errors.
- Persist ISO 8601 timestamps in `America/New_York`, with explicit numeric offsets
  (`-04:00` EDT and `-05:00` EST). Convert aware instants for comparisons across
  DST changes; avoid lexical ordering of offset timestamp strings. Market dates
  are separate from observation instants.
- Migrations are the schema authority. Initialization and repeat upgrades must be
  safe. Only security identities and Alembic metadata belong in the initial DB.
- Preserve source/as-of/collection/knowledge timestamps and calculation versions
  when future data arrives. Later corrections must retain provenance rather than
  silently replacing recommendation-time evidence.
- Longitudinal recommendation assessment begins when contracts and entry policies
  exist, with separate actual-trade records, policy-exit results, and continuing
  hold-to-expiry benchmarks. Missing/stale data remains explicit.
- Defer providers, strategy scaffolding, broker execution, cron, and the Claude
  Desktop / Robinhood MCP bridge protocol until their respective milestones.
