"""Publish a saved scan: build the day, merge it into gh-pages and optionally push."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.config import Settings
from traderadar.db.database import create_db_engine, session_scope
from traderadar.publish.charts import ChartSeries, chart_filename, load_chart_series
from traderadar.publish.git import (
    PublishError,
    _run_ok,
    copy_day,
    ensure_worktree,
    publish_commit_and_push,
)
from traderadar.publish.model import build_day_model, sanitize_label
from traderadar.publish.render import render_day, render_root
from traderadar.reports.export import load_scan


def _scan_provider() -> str:
    """The provider the scan command's service uses, so charts read the same snapshots."""
    import inspect

    from traderadar.strategies.service import LongCallScanService

    provider: str = inspect.signature(LongCallScanService).parameters["provider"].default
    return provider


@dataclass
class PublishResult:
    day: str
    rows: int
    charts: int
    commit: str | None
    build_dir: Path


def _watch_states(session: Session) -> dict[tuple[int, str], str]:
    from traderadar.db.models import StrategyCandidate
    from traderadar.watches.models import Watch

    states: dict[tuple[int, str], str] = {}
    query = (
        select(StrategyCandidate.security_id, StrategyCandidate.setup, Watch.state)
        .join(Watch, Watch.candidate_id == StrategyCandidate.candidate_id)
        .order_by(Watch.id)
    )
    for security_id, setup, state in session.execute(query):
        states[(security_id, setup)] = state  # newest watch wins
    return states


def _company_names(session: Session) -> dict[int, str]:
    """Stored names of active universe members, keyed by security id (first non-empty wins)."""
    from traderadar.db.models import Security, UniverseMembership

    query = (
        select(UniverseMembership.security_id, UniverseMembership.name)
        .join(Security, Security.id == UniverseMembership.security_id)
        .where(UniverseMembership.active.is_(True), UniverseMembership.name.is_not(None))
        .order_by(UniverseMembership.id)
    )
    names: dict[int, str] = {}
    for security_id, name in session.execute(query):
        if name and name.strip():
            names.setdefault(security_id, name)
    return names


def publish_scan(
    settings: Settings,
    scan_id: str,
    build_dir: Path,
    *,
    push: bool,
    repo: Path,
    label: str | None = None,
) -> PublishResult:
    manifest, report = load_scan(settings.data_dir, scan_id)
    day = manifest.expected_session.isoformat()
    slug = sanitize_label(label) if label is not None else ""
    if label is not None and not slug:
        raise PublishError(f"label {label!r} has no letters or digits")
    folder = f"{day}-{slug}" if slug else day

    provider = _scan_provider()
    engine = create_db_engine(settings.database_path, settings.busy_timeout_ms)
    try:
        with session_scope(engine) as session:
            watch_states = _watch_states(session)
            names = _company_names(session)
            charts: dict[tuple[int, str], ChartSeries] = {}
            for candidates in report.ranked_candidates.values():
                for c in candidates:
                    series = load_chart_series(
                        session, c.security_id, provider, manifest.expected_session
                    )
                    if series.dates:
                        charts[(c.security_id, c.setup.value)] = series

    finally:
        engine.dispose()

    model = build_day_model(report, manifest, watch_states, charts, names)
    model.label = slug or None
    if slug:
        build_dir = build_dir / folder
    by_path = {
        f"charts/{chart_filename(c.symbol, c.setup.value)}": charts[(c.security_id, c.setup.value)]
        for candidates in report.ranked_candidates.values()
        for c in candidates
        if (c.security_id, c.setup.value) in charts
    }

    if not push:
        # Local preview only: gh-pages is not touched, so nothing can be pushed later by accident.
        render_day(model, build_dir, by_path)
        return PublishResult(
            day=folder, rows=len(model.rows), charts=len(charts), commit=None, build_dir=build_dir
        )

    worktree = settings.data_dir / "publish" / "gh-pages-worktree"
    ensure_worktree(repo, worktree)
    if _run_ok(["status", "--porcelain"], worktree):
        raise PublishError(f"gh-pages worktree {worktree} has uncommitted changes; clean it first")

    render_day(model, build_dir, by_path)
    copy_day(build_dir, worktree, folder)
    days = sorted(p.name for p in (worktree / "days").iterdir() if p.is_dir())
    render_root(days, worktree)
    commit = publish_commit_and_push(worktree, folder, push)
    return PublishResult(
        day=folder, rows=len(model.rows), charts=len(charts), commit=commit, build_dir=build_dir
    )
