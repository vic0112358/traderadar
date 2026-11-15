"""Local watch commands and offline rescanning; discovery has no side effects."""

from typing import Any

import typer

from traderadar.config import Settings
from traderadar.db.database import session_scope
from traderadar.db.models import Security, StrategyCandidate, StrategyObservation
from traderadar.quant_cli import command, database


def consume_scan(settings: Settings, report: Any) -> dict[str, Any]:
    from traderadar.watches.service import consume_report

    with database(settings) as engine, session_scope(engine) as session:
        return consume_report(session, report)


def update_watches(settings: Settings) -> dict[str, Any]:
    """Expire first, then evaluate each original candidate's exact strategy contract."""
    from traderadar.cli import _technical_config
    from traderadar.features.contracts import FeatureConfig
    from traderadar.features.engine import configuration_fingerprint
    from traderadar.market.calendar import NYSECalendar
    from traderadar.options.long_dated.wiring import build_gate
    from traderadar.strategies.config import LongCallConfig
    from traderadar.strategies.service import LongCallScanService
    from traderadar.watches import service

    warnings: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    updates: list[dict[str, Any]] = []
    feature_config = _technical_config(settings)
    with database(settings) as engine:
        with session_scope(engine) as session:
            expiration = service.expire(session)
            active = service.list_watches(session)
            streams = []
            for watch in active:
                candidate = session.get(StrategyCandidate, watch["candidate_id"])
                if candidate is None:
                    raise ValueError("Watch candidate is unavailable")
                source = session.get(StrategyObservation, watch["original_observation_id"])
                security = session.get(Security, candidate.security_id)
                if source is None or security is None:
                    raise ValueError("Watch source evidence is unavailable")
                try:
                    config = LongCallConfig.model_validate(source.payload["strategy_config"])
                    if (
                        config.strategy_version != LongCallConfig().strategy_version
                        or config.fingerprint != candidate.config_fingerprint
                    ):
                        raise ValueError("Original strategy version/configuration is unsupported")
                    for frame, key in (("1d", "daily_snapshot"), ("1w", "weekly_snapshot")):
                        snapshot = source.payload.get(key)
                        if frame == "1w" and source.payload.get("weekly_snapshot") is None:
                            continue
                        expected = feature_config.model_copy(update={"timeframe": frame})
                        if not isinstance(snapshot, dict) or any(
                            snapshot.get(field) != value
                            for field, value in {
                                "configuration_fingerprint": configuration_fingerprint(expected),
                                "calculation_version": FeatureConfig().calculation_version,
                                "adjustment_version": FeatureConfig().adjustment_version,
                            }.items()
                        ):
                            raise ValueError(
                                f"Original {frame} feature contract is unavailable or changed; "
                                "watch rescan skipped"
                            )
                except (ValueError, KeyError) as exc:
                    warnings.append({"candidate_id": candidate.candidate_id, "warning": str(exc)})
                    continue
                streams.append(
                    (
                        security.symbol,
                        candidate.profile,
                        candidate.setup,
                        config,
                        source.payload.get("weekly_snapshot") is not None,
                        candidate.candidate_id,
                    )
                )
        for symbol, profile, setup, config, weekly, candidate_id in streams:
            scanner = LongCallScanService(
                lambda: session_scope(engine),
                NYSECalendar(),
                config=config,
                option_gate=build_gate(settings, lambda: session_scope(engine)),
                feature_config=feature_config,
                eligibility_settings={
                    "min_price": settings.min_price,
                    "min_average_volume": settings.min_average_volume,
                    "min_history_sessions": settings.min_history_sessions,
                    "exclude_leveraged_inverse_etfs": settings.exclude_leveraged_inverse_etfs,
                },
            )
            report = scanner.scan([symbol], profile=profile, setups=[setup], weekly_context=weekly)
            if any(a.candidate_id != candidate_id for a in report.assessments):
                raise ValueError("Watch rescan changed original candidate identity")
            with session_scope(engine) as session:
                updates.append(service.consume_report(session, report))
            errors.extend(report.errors)
    return {"expiration": expiration, "updates": updates, "warnings": warnings, "errors": errors}


def register_watch_commands(app: typer.Typer) -> None:
    group = typer.Typer(no_args_is_help=True, help="Offline watches and local technical alerts.")
    app.add_typer(group, name="watch")

    def operation(ctx: typer.Context, name: str, **kwargs: Any) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.watches import service

            with database(settings) as engine, session_scope(engine) as session:
                return getattr(service, name)(session, **kwargs)

        command(ctx, run)

    @group.command("list")
    def list_command(ctx: typer.Context, all_: bool = typer.Option(False, "--all")) -> None:
        operation(ctx, "list_watches", include_terminal=all_)

    @group.command("show")
    def show_command(ctx: typer.Context, watch_id: int) -> None:
        operation(ctx, "show", watch_id=watch_id)

    @group.command("add")
    def add_command(
        ctx: typer.Context,
        observation_id: int = typer.Option(..., "--observation-id", min=1),
        days: int = typer.Option(7, "--days", min=1),
    ) -> None:
        operation(ctx, "add", observation_id=observation_id, days=days)

    @group.command("update")
    def update_command(ctx: typer.Context) -> None:
        failed = False

        def run(settings: Settings) -> dict[str, Any]:
            nonlocal failed
            result = update_watches(settings)
            failed = bool(result["errors"])
            return result

        command(ctx, run)
        if failed:
            raise typer.Exit(code=1)

    @group.command("close")
    def close_command(ctx: typer.Context, watch_id: int) -> None:
        operation(ctx, "close", watch_id=watch_id)

    @group.command("alerts")
    def alerts_command(
        ctx: typer.Context, watch_id: int | None = typer.Option(None, "--watch-id")
    ) -> None:
        operation(ctx, "alerts", watch_id=watch_id)
