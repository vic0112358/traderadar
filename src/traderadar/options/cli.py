"""Explicit offline bridge and contract-ranking commands."""

from datetime import datetime
from pathlib import Path
from typing import Any

import typer
from sqlalchemy.orm import Session

from traderadar.config import Settings
from traderadar.db.database import session_scope
from traderadar.db.models import Security, StrategyCandidate, StrategyObservation
from traderadar.quant_cli import command, database, local_file


def _asof(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("--asof requires an explicit timezone offset")
    return result


def _source(
    session: Session,
    asof: datetime,
    security_id: int | None,
    observation_id: int | None,
    watch_id: int | None,
) -> tuple[int, dict[str, Any]]:
    if sum(value is not None for value in (security_id, observation_id, watch_id)) != 1:
        raise ValueError("Choose exactly one --security-id, --observation-id or --watch-id")
    link: dict[str, Any] = {"entry_ready": False, "purpose": "CONTRACT_REVIEW_ONLY"}
    if watch_id is not None:
        from traderadar.watches.contracts import ACTIVE_STATES
        from traderadar.watches.models import Watch

        watch = session.get(Watch, watch_id)
        if watch is None:
            raise ValueError("Unknown watch ID")
        if watch.state not in ACTIVE_STATES or asof >= datetime.fromisoformat(
            watch.payload["expires_at"]
        ):
            raise ValueError("Watch is no longer active")
        if datetime.fromisoformat(watch.payload["discovered_at"]) > asof:
            raise ValueError("Watch was not available at --asof")
        observation_id = watch.original_observation_id
        link.update(watch_id=watch.id, watch_state=watch.state)
    if observation_id is not None:
        row = session.get(StrategyObservation, observation_id)
        if row is None:
            raise ValueError("Unknown strategy observation")
        if datetime.fromisoformat(row.observed_at) > asof or row.signal_session > asof.date():
            raise ValueError("Strategy observation was not available at --asof")
        candidate = session.get(StrategyCandidate, row.candidate_id)
        if candidate is None:
            raise ValueError("Source candidate is unavailable")
        security_id = candidate.security_id
        link.update(
            observation_id=row.id,
            candidate_id=row.candidate_id,
            thesis_id=f"strategy-observation:{row.id}",
            reconstructed=row.reconstructed,
            profile=candidate.profile,
            setup=candidate.setup,
        )
    assert security_id is not None
    if session.get(Security, security_id) is None:
        raise ValueError("Unknown security ID")
    return security_id, link


def register_options_commands(group: typer.Typer) -> None:
    from traderadar.options.long_dated.cli import register_eligibility_commands

    register_eligibility_commands(group)

    @group.command("request")
    def request(
        ctx: typer.Context,
        observation_id: int | None = typer.Option(None, "--observation-id", min=1),
        watch_id: int | None = typer.Option(None, "--watch-id", min=1),
        security_id: list[int] | None = typer.Option(None, "--security-id"),
        contract_id: list[str] | None = typer.Option(None, "--contract-id"),
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.options.bridge import create_request

            with database(settings) as engine, session_scope(engine) as session:
                return create_request(
                    session,
                    settings.data_dir / "bridge",
                    observation_id=observation_id,
                    watch_id=watch_id,
                    security_ids=security_id,
                    contract_ids=contract_id,
                )

        command(ctx, run)

    @group.command("import-response")
    def import_response_command(
        ctx: typer.Context, file: Path = typer.Option(..., "--file")
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.options.bridge import import_response

            with database(settings) as engine, session_scope(engine) as session:
                return import_response(session, settings.data_dir / "bridge", local_file(file))

        command(ctx, run)

    @group.command("bridge-status")
    def bridge_status(ctx: typer.Context) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.options.bridge import status

            return status(settings.data_dir / "bridge")

        command(ctx, run)

    def select_contracts(
        ctx: typer.Context,
        kind: str,
        asof: str,
        security_id: int | None,
        observation_id: int | None,
        watch_id: int | None,
        profile: str,
        limit: int,
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.options.selection import rank_long_calls, rank_pcs

            at = _asof(asof)
            with database(settings) as engine, session_scope(engine) as session:
                identity, source = _source(session, at, security_id, observation_id, watch_id)
                if kind == "long-call":
                    effective_profile = source.get("profile", profile.upper())
                    result = rank_long_calls(session, identity, at, profile=effective_profile)
                else:
                    result = rank_pcs(session, identity, at)
                    source["exploratory_underlying_link"] = observation_id is not None or (
                        watch_id is not None
                    )
                result["source"] = source
                result["display_limit"] = limit
                result["ranked_count"] = len(result.get("ranked", []))
                result["ranked"] = result.get("ranked", [])[:limit]
                return result

        command(ctx, run)

    @group.command("long-calls")
    def long_calls(
        ctx: typer.Context,
        asof: str = typer.Option(..., "--asof"),
        security_id: int | None = typer.Option(None, "--security-id", min=1),
        observation_id: int | None = typer.Option(None, "--observation-id", min=1),
        watch_id: int | None = typer.Option(None, "--watch-id", min=1),
        profile: str = typer.Option("CORE", "--profile"),
        limit: int = typer.Option(20, "--limit", min=1),
    ) -> None:
        select_contracts(
            ctx, "long-call", asof, security_id, observation_id, watch_id, profile, limit
        )

    @group.command("pcs")
    def pcs(
        ctx: typer.Context,
        asof: str = typer.Option(..., "--asof"),
        security_id: int | None = typer.Option(None, "--security-id", min=1),
        observation_id: int | None = typer.Option(None, "--observation-id", min=1),
        watch_id: int | None = typer.Option(None, "--watch-id", min=1),
        limit: int = typer.Option(20, "--limit", min=1),
    ) -> None:
        select_contracts(ctx, "pcs", asof, security_id, observation_id, watch_id, "CORE", limit)
