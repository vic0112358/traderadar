# Architecture

[The architecture plan](../plans/traderadar_architecture_plan.md) is the complete
long-term design. Milestone 1 implements the local package foundation: typed
configuration, a Typer CLI, SQLite through SQLAlchemy, and packaged Alembic
migrations. It works offline and makes no provider or broker requests.

The installed console command uses the current directory as its project root
unless explicitly configured otherwise. Runtime files default to that root's
`.traderadar/` directory; configured locations must remain beneath the selected
project root. Package resources contain defaults and migrations so a
wheel works outside this source checkout.

Configuration resolves as defaults < YAML < environment < CLI. Storage owns
schema creation and migration; CLI commands expose initialization and database
status without mixing future provider or strategy logic into this layer.

Future work follows data → features → market state → strategies → options →
opportunity lifecycle → outcomes. Strategies consume reusable features rather
than fetching data or issuing SQL. No autonomous trading or order placement is
part of the product.

The first contract-specific recommendations must preserve immutable evidence,
exact legs, entry assumptions, and policy versions. Daily paper-trade history
will evaluate recommended exits and a separate hold-to-expiry benchmark, whether
or not a user actually trades. Those tables and workflows are deferred; the
foundation does not pretend to implement them.

The existing Claude Desktop / Robinhood MCP schedules remain a candidate source
of live options observations. The file/artifact bridge, identifiers, validation,
cutoffs, retries, and idempotent import protocol must be designed with that
existing workflow before implementation. Direct Robinhood authentication and
cron integration are not required in Milestone 1.
