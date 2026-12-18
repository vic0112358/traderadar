"""Explicit offline quant commands; heavy adapters are constructed only on invocation."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

import typer
from sqlalchemy.exc import SQLAlchemyError

from traderadar.config import Settings
from traderadar.db.database import create_db_engine, database_status, session_scope
from traderadar.db.models import StrategyObservation
from traderadar.errors import DatabaseError, TradeRadarError


def local_file(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(Path.cwd().resolve()):
        raise ValueError("Input files must remain inside this project")
    return resolved


def read_json(path: Path) -> Any:
    import json

    return json.loads(local_file(path).read_text())


@contextmanager
def database(settings: Settings) -> Iterator[Any]:
    if not database_status(settings.database_path)["up_to_date"]:
        raise DatabaseError("Database requires upgrade; run traderadar db upgrade")
    engine = create_db_engine(settings.database_path, settings.busy_timeout_ms)
    try:
        yield engine
    finally:
        engine.dispose()


def command(ctx: typer.Context, operation: Callable[[Settings], Any]) -> None:
    from traderadar.cli import _emit, _fail, _settings

    try:
        result = operation(_settings(ctx.obj))
        if hasattr(result, "model_dump"):
            result = result.model_dump(mode="json")
        _emit(ctx.obj, result if isinstance(result, dict) else {"results": result})
    except (TradeRadarError, ValueError, OSError, LookupError, SQLAlchemyError) as exc:
        _fail(ctx.obj, exc if isinstance(exc, TradeRadarError) else ValueError(str(exc)))


def capture_scan(settings: Settings, report: Any, *, imported: bool = False) -> Any:
    """Resolve actual persisted observation dependencies rather than trusting export IDs."""
    from traderadar.reports.export import persist_scan

    fingerprints = {}
    configurations = {}
    with database(settings) as engine, session_scope(engine) as session:
        for a in report.assessments:
            if a.observation_id is None:
                raise ValueError("A scan manifest requires original persisted observation IDs")
            row = session.get(StrategyObservation, a.observation_id)
            if row is None or row.signal_session != a.signal_session:
                raise ValueError("Scan references an unknown or mismatched source observation")
            original = row.payload["assessment"]
            if (original["security_id"], original["setup"], original["state"]) != (
                a.security_id,
                a.setup.value,
                a.state.value,
            ):
                raise ValueError("Export assessment does not match its persisted source")
            frozen = a.model_dump(mode="json", exclude={"candidate_id", "observation_id"})
            if any(
                frozen.get(k) != v
                for k, v in original.items()
                if k not in {"candidate_id", "observation_id"}
            ):
                raise ValueError("Export contains changed source assessment evidence")
            fingerprints[str(row.id)] = row.input_fingerprint
            configurations[str(row.id)] = row.payload.get("strategy_config", {})
    return persist_scan(
        report,
        settings.data_dir,
        project_root=Path.cwd(),
        configuration={"source_strategy_configurations": configurations},
        source_fingerprints=fingerprints,
        diagnostics={
            "errors": report.errors,
            "evaluated": report.evaluated,
            "imported_existing_scan": imported,
        },
    )


def _observation(settings: Settings, observation_id: int) -> tuple[dict[str, Any], list[Any]]:
    from traderadar.features.service import FeatureService
    from traderadar.market.calendar import NYSECalendar

    with database(settings) as engine, session_scope(engine) as session:
        row = session.get(StrategyObservation, observation_id)
        if row is None:
            raise ValueError("Unknown strategy observation")
        payload = dict(row.payload)
        payload.update(
            observation_id=row.id,
            signal_session=row.signal_session,
            security_id=row.payload["assessment"]["security_id"],
        )
        bars = FeatureService(lambda: session_scope(engine), NYSECalendar())._bars(
            session, payload["security_id"], row.signal_session
        )
        return payload, bars


def register_quant_commands(app: typer.Typer, data_app: typer.Typer) -> None:
    reports = typer.Typer(help="Capture and export immutable offline scan reports.")
    outcomes = typer.Typer(help="Collect hypothetical underlying outcomes, not option trades.")
    validation = typer.Typer(help="Preregister and evaluate chronological research trials.")
    research = typer.Typer(help="Shadow context; production scoring remains unchanged.")
    options = typer.Typer(help="Explicit imported option observations and scenario economics.")
    paper = typer.Typer(help="Separate hypothetical option recommendations and outcomes.")
    portfolio = typer.Typer(help="Diversity and paper allocation separate from raw ranks.")
    for name, group in (
        ("reports", reports),
        ("outcomes", outcomes),
        ("validation", validation),
        ("research", research),
        ("options", options),
        ("paper", paper),
        ("portfolio", portfolio),
    ):
        app.add_typer(group, name=name)

    @reports.command("capture")
    def reports_capture(ctx: typer.Context, file: Path = typer.Option(..., "--file")) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.strategies.contracts import ScanReport

            return capture_scan(settings, ScanReport.model_validate(read_json(file)), imported=True)

        command(ctx, run)

    @reports.command("export")
    def reports_export(
        ctx: typer.Context,
        scan_id: str = typer.Option(..., "--scan-id"),
        limit: int = typer.Option(20, "--limit", min=1),
        output_dir: Path | None = typer.Option(None, "--output-dir"),
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.reports.export import (
                build_ranking_report,
                load_scan,
                write_ranking_report,
            )

            manifest, scan = load_scan(settings.data_dir, scan_id)
            report = build_ranking_report(scan.assessments, manifest=manifest, limit=limit)
            return write_ranking_report(report, settings.data_dir, output_dir)

        command(ctx, run)

    def quality_service(settings: Settings, engine: Any, *, live: bool = False) -> Any:
        from traderadar.data_quality.service import DataQualityService
        from traderadar.data_quality.storage import ArtifactStore
        from traderadar.market.calendar import NYSECalendar

        artifacts = ArtifactStore(settings.data_dir / "diagnostics", project_root=Path.cwd())
        provider = None
        if live:
            from traderadar.providers.yahoo import YFinanceProvider

            provider = YFinanceProvider(
                cache_dir=settings.data_dir / "yfinance-cache", calendar=NYSECalendar()
            )
            provider.artifacts = artifacts
        return DataQualityService(
            lambda: session_scope(engine), artifacts, calendar=NYSECalendar(), provider=provider
        )

    @data_app.command("quality")
    def data_quality(
        ctx: typer.Context,
        since: str | None = typer.Option(None, "--since"),
        stage: str | None = typer.Option(None, "--stage"),
    ) -> None:
        def run(settings: Settings) -> Any:
            with database(settings) as engine:
                return quality_service(settings, engine).quality_report(
                    since=date.fromisoformat(since) if since else None, stage=stage
                )

        command(ctx, run)

    @data_app.command("inspect-receipt")
    def inspect_receipt(ctx: typer.Context, receipt_id: int) -> None:
        def run(settings: Settings) -> Any:
            with database(settings) as engine:
                return quality_service(settings, engine).inspect_receipt(receipt_id)

        command(ctx, run)

    @data_app.command("replay-receipt")
    def replay_receipt(ctx: typer.Context, receipt_id: int) -> None:
        def run(settings: Settings) -> Any:
            with database(settings) as engine:
                return quality_service(settings, engine).replay_receipt(receipt_id)

        command(ctx, run)

    @data_app.command("diagnose")
    def diagnose(
        ctx: typer.Context,
        symbol: str = typer.Option(..., "--symbol"),
        session: str = typer.Option(..., "--session"),
    ) -> None:
        def run(settings: Settings) -> Any:
            with database(settings) as engine:
                return quality_service(settings, engine, live=True).diagnose(
                    symbol=symbol, session_date=date.fromisoformat(session)
                )

        command(ctx, run)

    @outcomes.command("collect")
    def outcomes_collect(
        ctx: typer.Context,
        through: str = typer.Option(..., "--through"),
        policy_file: Path | None = typer.Option(None, "--policy"),
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.outcomes.contracts import OutcomePolicy
            from traderadar.outcomes.service import collect

            policy = OutcomePolicy(**read_json(policy_file)) if policy_file else OutcomePolicy()
            with database(settings) as engine, session_scope(engine) as session:
                return collect(session, date.fromisoformat(through), policy=policy)

        command(ctx, run)

    @outcomes.command("report")
    def outcomes_report(
        ctx: typer.Context,
        strategy_version: str = typer.Option(..., "--strategy-version"),
        start: str = typer.Option(..., "--from"),
        end: str = typer.Option(..., "--to"),
        outcome_id: list[int] | None = typer.Option(None, "--outcome-id"),
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.outcomes.report import report

            with database(settings) as engine, session_scope(engine) as session:
                return report(
                    session,
                    strategy_version,
                    date.fromisoformat(start),
                    date.fromisoformat(end),
                    outcome_ids=outcome_id,
                )

        command(ctx, run)

    @validation.command("register")
    def validation_register(ctx: typer.Context, spec: Path = typer.Option(..., "--spec")) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.validation.contracts import TrialSpec
            from traderadar.validation.service import register

            with database(settings) as engine, session_scope(engine) as session:
                row = register(
                    session, TrialSpec.model_validate(read_json(spec)).model_dump(mode="json")
                )
                return {"trial_id": row.trial_id, "event_id": row.event_id, "phase": row.phase}

        command(ctx, run)

    @validation.command("run")
    def validation_run(ctx: typer.Context, trial: str = typer.Option(..., "--trial")) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.validation.service import run as evaluate

            with database(settings) as engine, session_scope(engine) as session:
                return evaluate(session, trial)

        command(ctx, run)

    @research.command("geometry")
    def geometry(
        ctx: typer.Context,
        observation_id: int = typer.Option(..., "--observation-id"),
        run_id: str = typer.Option(..., "--run-id"),
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.research.service import ResearchService

            observation, bars = _observation(settings, observation_id)
            return ResearchService(
                settings.data_dir / "research", project_root=Path.cwd()
            ).geometry(run_id, observation, bars, reconstructed=True)

        command(ctx, run)

    @research.command("smc")
    def smc(
        ctx: typer.Context,
        observation_id: int = typer.Option(..., "--observation-id"),
        run_id: str = typer.Option(..., "--run-id"),
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.research.service import ResearchService

            observation, bars = _observation(settings, observation_id)
            return ResearchService(
                settings.data_dir / "research", project_root=Path.cwd()
            ).smc_sequences(
                run_id=run_id,
                observation_id=observation_id,
                security_id=observation["security_id"],
                decision_session=observation["signal_session"],
                bars=bars,
                reconstructed=True,
            )

        command(ctx, run)

    @research.command("relative")
    def relative(
        ctx: typer.Context,
        observation_id: int = typer.Option(..., "--observation-id"),
        run_id: str = typer.Option(..., "--run-id"),
        mapping: Path = typer.Option(..., "--mapping"),
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.db.models import Security
            from traderadar.features.service import FeatureService
            from traderadar.features.timeframes import aggregate_weekly
            from traderadar.market.calendar import NYSECalendar
            from traderadar.research.contracts import BenchmarkMapping
            from traderadar.research.service import ResearchService

            observation, bars = _observation(settings, observation_id)
            mappings = [BenchmarkMapping.model_validate(v) for v in read_json(mapping)]
            calendar = NYSECalendar()
            decision = observation["signal_session"]
            # Use the historical decision close, including early-close sessions.
            cutoff = calendar.calendar.session_close(str(decision)).to_pydatetime()
            benchmark_bars = {}
            with database(settings) as engine, session_scope(engine) as session:
                security = session.get(Security, observation["security_id"])
                if security is None:
                    raise ValueError("Observation security identity is unavailable")
                asset_type = security.asset_type
                features = FeatureService(lambda: session_scope(engine), calendar)
                for identity in {m.benchmark_id for m in mappings}:
                    benchmark_bars[identity] = features._bars(session, identity, decision)
            return ResearchService(
                settings.data_dir / "research", project_root=Path.cwd()
            ).relative_context(
                subject_bars=bars,
                benchmark_bars=benchmark_bars,
                subject_weekly=aggregate_weekly(bars, calendar=calendar, now=cutoff),
                benchmark_weekly={
                    identity: aggregate_weekly(source, calendar=calendar, now=cutoff)
                    for identity, source in benchmark_bars.items()
                },
                asset_type=asset_type,
                mapping=mappings,
                cutoff=cutoff,
                run_id=run_id,
                observation_id=observation_id,
                security_id=observation["security_id"],
                decision_session=decision,
                reconstructed=True,
            )

        command(ctx, run)

    @research.command("breadth")
    def breadth(
        ctx: typer.Context,
        file: Path = typer.Option(..., "--file"),
        run_id: str = typer.Option(..., "--run-id"),
    ) -> None:
        def run(settings: Settings) -> Any:
            from pydantic import BaseModel, ConfigDict, Field

            from traderadar.research.contracts import Metric, fingerprint
            from traderadar.research.regimes import UniverseMembership, compute_breadth
            from traderadar.research.repository import ResearchRepository

            class BreadthInput(BaseModel):
                model_config = ConfigDict(extra="forbid")
                membership: UniverseMembership
                returns: dict[int, Metric]
                session: date
                cutoff: datetime
                minimum_coverage: float = Field(default=0.90, ge=0, le=1)
                stale_security_ids: frozenset[int] = frozenset()
                historical: bool = True

            data = BreadthInput.model_validate(read_json(file))
            if data.cutoff.tzinfo is None or data.cutoff.utcoffset() is None:
                raise ValueError("Breadth cutoff must be timezone-aware")
            result = compute_breadth(
                **data.model_dump(exclude={"membership", "returns"}),
                membership=data.membership,
                returns=data.returns,
            )
            ResearchRepository(
                settings.data_dir / "research", project_root=Path.cwd()
            ).write_manifest(
                run_id,
                {
                    "version": "BREADTH_SHADOW_V1",
                    "input_fingerprint": fingerprint(data),
                    "snapshot": result.model_dump(mode="json"),
                    "baseline_score_effect": 0,
                },
            )
            return result

        command(ctx, run)

    @research.command("calibrate")
    def calibrate(
        ctx: typer.Context,
        file: Path = typer.Option(..., "--file"),
        trial: str = typer.Option(..., "--trial"),
        asof: str = typer.Option(..., "--asof"),
    ) -> None:
        def run(settings: Settings) -> Any:
            from pydantic import BaseModel, ConfigDict
            from sqlalchemy import select

            from traderadar.portfolio.repository import PortfolioRepository
            from traderadar.research.calibration import (
                CalibrationObservation,
                CalibrationProtocol,
                persist_calibration,
            )
            from traderadar.strategies.repository import fingerprint
            from traderadar.validation.models import ValidationTrial

            class CalibrationInput(BaseModel):
                model_config = ConfigDict(extra="forbid")
                observations: list[CalibrationObservation]
                protocol: CalibrationProtocol

            cutoff = datetime.fromisoformat(asof)
            if cutoff.tzinfo is None or cutoff.utcoffset() is None:
                raise ValueError("Calibration asof must be timezone-aware")
            data = CalibrationInput.model_validate(read_json(file))
            # Resolve the existing ledger before fitting or creating any artifact.
            with database(settings) as engine, session_scope(engine) as session:
                registration = session.scalar(
                    select(ValidationTrial).where(
                        ValidationTrial.trial_id == trial, ValidationTrial.phase == "REGISTERED"
                    )
                )
                if registration is None:
                    raise ValueError("Calibration requires an existing registered ValidationTrial")
                if fingerprint(registration.payload_json) != registration.spec_hash:
                    raise ValueError("Registered trial specification was modified")
                if datetime.fromisoformat(registration.registered_at) > cutoff:
                    raise ValueError("Trial was not registered at the calibration cutoff")
            return persist_calibration(
                data.observations,
                data.protocol,
                asof=cutoff,
                trial_id=trial,
                repository=PortfolioRepository(local_file(settings.project_root)),
            )

        command(ctx, run)

    from traderadar.options.cli import register_options_commands

    register_options_commands(options)

    @options.command("import")
    def options_import(ctx: typer.Context, file: Path = typer.Option(..., "--file")) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.options.service import OptionsService

            with database(settings) as engine, session_scope(engine) as session:
                return OptionsService(
                    session, settings.data_dir / "options" / "imports"
                ).import_file(local_file(file))

        command(ctx, run)

    @options.command("assess")
    def options_assess(
        ctx: typer.Context,
        candidate_id: str = typer.Option(..., "--candidate-id"),
        asof: str = typer.Option(..., "--asof"),
        contract_id: str | None = typer.Option(None, "--contract-id"),
        thesis_id: str | None = typer.Option(None, "--thesis-id"),
        pricing: Path | None = typer.Option(None, "--pricing"),
        legs_file: Path | None = typer.Option(None, "--legs"),
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.options.contracts import Leg
            from traderadar.options.pricing import PricingInputs
            from traderadar.options.service import OptionsService

            if contract_id and legs_file:
                raise ValueError("Choose --contract-id or --legs")
            legs = (
                [Leg.model_validate(v) for v in read_json(legs_file)]
                if legs_file
                else [Leg(contract_id=contract_id, signed_quantity=1)]
                if contract_id
                else None
            )
            inputs = PricingInputs(**read_json(pricing)) if pricing else None
            with database(settings) as engine, session_scope(engine) as session:
                return OptionsService(session, settings.data_dir / "options" / "imports").assess(
                    candidate_id,
                    datetime.fromisoformat(asof),
                    legs=legs,
                    thesis_id=thesis_id,
                    pricing_inputs=inputs,
                )

        command(ctx, run)

    @options.command("scenarios")
    def options_scenarios(
        ctx: typer.Context, assessment_id: str = typer.Option(..., "--assessment-id")
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.options.service import OptionsService

            with database(settings) as engine, session_scope(engine) as session:
                return {"scenarios": OptionsService(session).scenarios(assessment_id)}

        command(ctx, run)

    @paper.command("recommendations")
    def paper_recommendations(ctx: typer.Context) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.paper.service import PaperService

            with database(settings) as engine, session_scope(engine) as session:
                return {"recommendations": PaperService(session).recommendations()}

        command(ctx, run)

    @paper.command("recommend")
    def paper_recommend(
        ctx: typer.Context,
        assessment_id: str = typer.Option(..., "--assessment-id"),
        at: str = typer.Option(..., "--at"),
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.paper.service import PaperService

            with database(settings) as engine, session_scope(engine) as session:
                return PaperService(session).recommend(assessment_id, datetime.fromisoformat(at))

        command(ctx, run)

    @paper.command("mark")
    def paper_mark(ctx: typer.Context, asof: str = typer.Option(..., "--asof")) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.paper.service import PaperService

            with database(settings) as engine, session_scope(engine) as session:
                return PaperService(session).mark(datetime.fromisoformat(asof))

        command(ctx, run)

    @paper.command("outcomes")
    def paper_outcomes(
        ctx: typer.Context, recommendation_id: str = typer.Option(..., "--recommendation-id")
    ) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.paper.service import PaperService

            with database(settings) as engine, session_scope(engine) as session:
                return {"outcomes": PaperService(session).outcomes(recommendation_id)}

        command(ctx, run)

    @portfolio.command("assess")
    def portfolio_assess(ctx: typer.Context, file: Path = typer.Option(..., "--file")) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.portfolio.service import PortfolioService

            return PortfolioService(settings.data_dir / "portfolio").assess(read_json(file))

        command(ctx, run)

    @portfolio.command("explain")
    def portfolio_explain(ctx: typer.Context, run_id: str = typer.Option(..., "--run-id")) -> None:
        def run(settings: Settings) -> Any:
            from traderadar.portfolio.service import PortfolioService

            return PortfolioService(settings.data_dir / "portfolio").explain(run_id)

        command(ctx, run)

    @portfolio.command("allocate")
    def portfolio_allocate(
        ctx: typer.Context,
        run_id: str = typer.Option(..., "--run-id"),
        budget: str = typer.Option(..., "--budget"),
        currency: str = typer.Option("USD", "--currency"),
    ) -> None:
        def run(settings: Settings) -> Any:
            from decimal import Decimal

            from traderadar.portfolio.service import PortfolioService

            return PortfolioService(settings.data_dir / "portfolio").allocate(
                run_id, Decimal(budget), currency
            )

        command(ctx, run)
