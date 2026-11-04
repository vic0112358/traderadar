"""Deterministic exports; source observations and raw scores remain unchanged."""

import csv
import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from traderadar.reports.contracts import RankingReport, ScanManifest
from traderadar.strategies.contracts import CandidateAssessment, ScanReport
from traderadar.strategies.scoring import rank_key, ranking_score


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def confined(root: Path, target: Path) -> Path:
    base, path = root.resolve(), target.resolve()
    if not path.is_relative_to(base):
        raise ValueError(
            "Report paths must remain inside the configured project-local data directory"
        )
    return path


def source_state(project_root: Path) -> dict[str, Any]:
    """Hash relevant tracked and untracked application source, never local secrets."""
    root = project_root.resolve()
    files = [
        p
        for folder in ("src", "configs")
        for p in (root / folder).rglob("*")
        if p.is_file() and p.suffix in {".py", ".yaml", ".yml", ".json"}
    ]
    files += [root / name for name in ("pyproject.toml", "uv.lock") if (root / name).is_file()]
    content = [
        (str(p.relative_to(root)), hashlib.sha256(p.read_bytes()).hexdigest())
        for p in sorted(files)
    ]
    result: dict[str, Any] = {
        "content_sha256": digest(content),
        "git_commit": None,
        "git_dirty": None,
        "dirty_tree_sha256": None,
    }
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
        ).stdout.strip()
        changes = subprocess.run(
            ["git", "diff", "--binary", "HEAD"], cwd=root, capture_output=True, check=True
        ).stdout
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=root, capture_output=True, check=True
        ).stdout
        result.update(
            git_commit=commit,
            git_dirty=bool(status),
            dirty_tree_sha256=hashlib.sha256(changes + canonical(content).encode()).hexdigest(),
        )
    except (OSError, subprocess.CalledProcessError):
        pass
    return result


def _write_bundle(root: Path, destination: Path, files: dict[str, str]) -> None:
    """Publish the directory once; failed writes never expose a partial bundle."""
    destination = confined(root, destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        for name, value in files.items():
            if (
                not (destination / name).is_file()
                or (destination / name).read_bytes().decode("utf-8") != value
            ):
                raise ValueError("Immutable report collision; existing content differs")
        return
    temporary = Path(tempfile.mkdtemp(prefix=".report-", dir=destination.parent))
    try:
        for name, value in files.items():
            (temporary / name).write_text(value, encoding="utf-8")
        os.rename(temporary, destination)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def persist_scan(
    report: ScanReport,
    data_dir: Path,
    *,
    project_root: Path,
    configuration: dict[str, Any],
    source_fingerprints: dict[str, str],
    diagnostics: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> ScanManifest:
    now = now or datetime.now(ZoneInfo("America/New_York"))
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Report creation time must be timezone-aware")
    payload = report.model_dump(mode="json")
    # IDs/calculation identity do not depend on repeated execution's timestamps/counts.
    stable = dict(payload)
    stable.pop("scan_id", None)
    stable.pop("persisted", None)
    stable.pop("reused", None)
    state = source_state(project_root)
    identity = digest(
        {
            "scan": stable,
            "configuration": configuration,
            "source_state": state,
            "fingerprints": source_fingerprints,
        }
    )
    scan_id = "scan-" + identity[:24]
    destination = confined(data_dir, data_dir / "reports" / scan_id)
    existing = destination / "manifest.json"
    if existing.exists():
        manifest = ScanManifest.model_validate_json(existing.read_text())
        if manifest.calculation_id != identity:
            raise ValueError("Scan identity collision")
        if (destination / "scan.json").read_text() != canonical(stable):
            raise ValueError("Existing scan payload failed integrity check")
        return manifest
    manifest = ScanManifest(
        scan_id=scan_id,
        calculation_id=identity,
        created_at=now,
        knowledge_cutoff=now,
        expected_session=report.expected_session,
        strategy_version=report.strategy_version,
        reconstructed=any(a.reconstructed for a in report.assessments),
        source_state=state,
        configuration=configuration,
        source_observation_ids=sorted(
            {a.observation_id for a in report.assessments if a.observation_id is not None}
        ),
        source_fingerprints=source_fingerprints,
        scan_sha256=digest(stable),
        diagnostics=diagnostics or {},
    )
    _write_bundle(
        data_dir,
        destination,
        {"manifest.json": manifest.model_dump_json(indent=2), "scan.json": canonical(stable)},
    )
    return manifest


def load_scan(data_dir: Path, scan_id: str) -> tuple[ScanManifest, ScanReport]:
    directory = confined(data_dir, data_dir / "reports" / scan_id)
    manifest = ScanManifest.model_validate_json((directory / "manifest.json").read_text())
    raw = json.loads((directory / "scan.json").read_text())
    if manifest.scan_id != scan_id or digest(raw) != manifest.scan_sha256:
        raise ValueError("Scan manifest/payload integrity mismatch")
    return manifest, ScanReport.model_validate(raw)


def component_category(name: str) -> str:
    if name.startswith("bb_"):
        return "Bollinger location"
    if name in {"target_proximity", "approach", "side_of_target"}:
        return "EMA location"
    if name in {"breakout_location", "bullish_body", "top_quarter_close"}:
        return "Breakout location"
    if "slope" in name or name == "ema_ordering":
        return "Trend"
    if name.startswith("smc_"):
        return "SMC"
    if name.startswith("freshness_"):
        return "Entry freshness"
    if name in {"daily_body_location", "rvol_participation", "above_mean_volume"}:
        return "Price/volume"
    if name in {
        "recent_bullish_cross",
        "k_recovery_above20",
        "current_kd_relationship",
        "k_rising",
        "k_above_d",
        "k_below80",
        "rsi14_rising",
        "rsi14_healthy_range",
        "macd_histogram_improving",
        "recent_bullish_macd_cross",
    }:
        return "Momentum"
    raise ValueError(f"Unmapped score component: {name}")


def _old_key(a: CandidateAssessment) -> tuple[Any, ...]:
    score = a.score
    return (
        *rank_key(a)[:3],
        -(score.technical_normalized or 0) if score else 0,
        -(score.earned_points if score else 0),
        a.symbol,
        a.setup.value,
        a.security_id,
    )


def build_ranking_report(
    assessments: list[CandidateAssessment],
    *,
    manifest: ScanManifest,
    limit: int = 20,
    distinct_security: bool = True,
) -> RankingReport:
    if limit < 1:
        raise ValueError("limit must be positive")
    qualified = [
        a
        for a in assessments
        if a.state in {"DEVELOPING", "TECHNICAL_CONFIRMATION"} and a.score is not None
    ]
    old_ranks: dict[int | str, int] = {}
    for a in sorted(qualified, key=_old_key):
        key: int | str = a.security_id if distinct_security else str(a.observation_id)
        old_ranks.setdefault(key, len(old_ranks) + 1)
    rows: list[dict[str, Any]] = []
    components: list[dict[str, Any]] = []
    seen: set[int] = set()
    for a in sorted(qualified, key=rank_key):
        if distinct_security and a.security_id in seen:
            continue
        seen.add(a.security_id)
        score = a.score
        assert score is not None
        rank = len(rows) + 1
        key = a.security_id if distinct_security else str(a.observation_id)
        rows.append(
            {
                "rank": rank,
                "old_rank": old_ranks[key],
                "security_id": a.security_id,
                "symbol": a.symbol,
                "setup": a.setup.value,
                "state": a.state.value,
                "phase": a.phase,
                "old_points": score.earned_points,
                "old_maximum": score.configured_max,
                "ranking_score": ranking_score(score),
                "ranking_maximum": 100,
                "coverage": score.coverage,
                "candidate_id": a.candidate_id,
                "observation_id": a.observation_id,
                "drawdown_52w": a.evidence.get("drawdown_52w"),
            }
        )
        for c in score.components:
            components.append(
                {
                    "rank": rank,
                    "symbol": a.symbol,
                    "setup": a.setup.value,
                    "category": component_category(c.name),
                    "component": c.name,
                    "maximum_points": c.maximum,
                    "earned_points": c.earned_points,
                    "available": c.available,
                    "observed_value": canonical(c.value),
                    "warnings": "; ".join(c.warnings),
                    "reasons": "; ".join(c.reasons),
                }
            )
        if len(rows) == limit:
            break
    identity = digest(
        {
            "scan": manifest.calculation_id,
            "limit": limit,
            "distinct_security": distinct_security,
            "version": "FRESHNESS_MULTIPLIER_V1",
        }
    )
    return RankingReport(
        report_id="ranking-" + identity[:24],
        scan_id=manifest.scan_id,
        calculation_id=identity,
        expected_session=manifest.expected_session,
        limit=limit,
        distinct_security=distinct_security,
        rows=rows,
        components=components,
        diagnostics={**manifest.diagnostics, "scan_manifest": manifest.model_dump(mode="json")},
    )


def _csv(rows: list[dict[str, Any]], columns: list[str]) -> str:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns)
    writer.writeheader()
    writer.writerows(
        {k: canonical(v) if isinstance(v, (list, dict)) else v for k, v in row.items()}
        for row in rows
    )
    return stream.getvalue()


def write_ranking_report(
    report: RankingReport, data_dir: Path, destination: Path | None = None
) -> dict[str, Any]:
    destination = destination or data_dir / "reports" / report.report_id
    rows = report.rows
    summary_columns = list(rows[0]) if rows else ["rank", "symbol", "old_points", "ranking_score"]
    component_columns = (
        list(report.components[0]) if report.components else ["category", "component"]
    )
    lines = [
        f"# Ranked setups — {report.expected_session}",
        "",
        "| Rank | Symbol | Setup | Old / 80 | Ranking / 100 | Coverage |",
        "|---:|---|---|---:|---:|---:|",
    ]
    for row in rows:
        adjusted = row["ranking_score"]
        lines.append(
            f"| {row['rank']} | {row['symbol']} | {row['setup']} | "
            f"{row['old_points']:.1f} | {adjusted:.1f} | {row['coverage']:.0%} |"
            if adjusted is not None
            else f"| {row['rank']} | {row['symbol']} | {row['setup']} | "
            f"{row['old_points']:.1f} | unavailable | {row['coverage']:.0%} |"
        )
    files = {
        "report.json": report.model_dump_json(indent=2),
        "summary.csv": _csv(rows, summary_columns),
        "components.csv": _csv(report.components, component_columns),
        "summary.md": "\n".join(lines) + "\n",
    }
    manifest = {
        "report_id": report.report_id,
        "scan_id": report.scan_id,
        "calculation_id": report.calculation_id,
        "ranking_version": report.ranking_version,
        "sha256": {
            name: hashlib.sha256(value.encode()).hexdigest() for name, value in files.items()
        },
    }
    files["manifest.json"] = canonical(manifest)
    _write_bundle(data_dir, destination, files)
    return {**manifest, "directory": str(destination.resolve()), "selected": len(rows)}
