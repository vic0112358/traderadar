"""Explicit refresh and offline inspection of early long-call eligibility."""

from collections import Counter
from datetime import datetime
from typing import Any

import typer
from sqlalchemy import select

from traderadar.config import Settings
from traderadar.db.database import session_scope
from traderadar.db.models import Security
from traderadar.quant_cli import command, database


def _scope(
    engine: Any, settings: Settings, symbols: list[str] | None
) -> list[tuple[int, str, float | None]]:
    from traderadar.db.repository import get_cached_bars
    from traderadar.ingestion import IngestionService
    from traderadar.market.calendar import NYSECalendar

    if symbols:
        with session_scope(engine) as session:
            rows = list(session.scalars(select(Security)))
            chosen = []
            for name in sorted({s.strip().upper() for s in symbols}):
                matches = [r for r in rows if r.symbol == name and r.listing_status == "ACTIVE"]
                if len(matches) != 1:
                    raise ValueError(f"Unknown, inactive or ambiguous symbol: {name}")
                row = matches[0]
                bars = get_cached_bars(session, row.id, "yfinance")
                chosen.append((row.id, row.symbol, float(bars[-1].close) if bars else None))
            return chosen
    basics = IngestionService(
        lambda: session_scope(engine),
        None,
        None,
        NYSECalendar(),
        min_price=settings.min_price,
        min_average_volume=settings.min_average_volume,
        min_history_sessions=settings.min_history_sessions,
        exclude_leveraged_inverse_etfs=settings.exclude_leveraged_inverse_etfs,
    ).cache_status()["symbols"]
    return [
        (r["security_id"], r["symbol"], r["basic_eligibility"].get("latest_close"))
        for r in basics
        if r["basic_eligibility"]["status"] == "PASS"
    ]


def register_eligibility_commands(options: typer.Typer) -> None:
    group = typer.Typer(
        no_args_is_help=True, help="Early cached long-dated call availability/OI gate."
    )
    options.add_typer(group, name="eligibility")

    def operation(
        ctx: typer.Context,
        symbols: list[str] | None,
        *,
        refresh: bool,
        force: bool = False,
        asof: str | None = None,
    ) -> None:
        def run(settings: Settings) -> dict[str, Any]:
            from traderadar.options.long_dated.wiring import build_gate

            at = datetime.fromisoformat(asof) if asof else None
            if at is not None and (at.tzinfo is None or at.utcoffset() is None):
                raise ValueError("--asof requires an explicit timezone offset")
            with database(settings) as engine:
                scope = _scope(engine, settings, symbols)
                gate = build_gate(settings, lambda: session_scope(engine))
                result = (
                    gate.refresh_many(scope, force=force)
                    if refresh
                    else gate.statuses([r[0] for r in scope], asof=at)
                )
                return {
                    "selected": len(scope),
                    "mode": "REFRESH" if refresh else "CACHED_ONLY",
                    "counts": dict(Counter(r["status"] for r in result.values())),
                    "policy": settings.long_dated_options.model_dump(mode="json"),
                    "symbols": [
                        {"security_id": sid, "symbol": name, "eligibility": result[sid]}
                        for sid, name, _ in scope
                    ],
                }

        command(ctx, run)

    @group.command("update")
    def update(
        ctx: typer.Context,
        symbol: list[str] | None = typer.Option(None, "--symbol"),
        force: bool = typer.Option(False, "--force", help="Ignore cached refresh TTLs."),
    ) -> None:
        operation(ctx, symbol, refresh=True, force=force)

    @group.command("status")
    def status(
        ctx: typer.Context,
        symbol: list[str] | None = typer.Option(None, "--symbol"),
        asof: str | None = typer.Option(None, "--asof"),
    ) -> None:
        operation(ctx, symbol, refresh=False, asof=asof)
