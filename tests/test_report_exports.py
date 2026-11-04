import csv
import json
from datetime import datetime

import pytest

from traderadar.reports.export import (
    build_ranking_report,
    load_scan,
    persist_scan,
    write_ranking_report,
)
from traderadar.strategies.contracts import CandidateAssessment, ScanReport, TechnicalScore


def sample():
    score = TechnicalScore(
        components=[
            dict(name="target_proximity", maximum=60, earned_points=36, available=True),
            dict(
                name="freshness_first_confirmation_age", maximum=10, earned_points=9, available=True
            ),
            dict(name="freshness_extension", maximum=10, earned_points=9, available=True),
        ],
        earned_points=54,
        available_max=80,
        coverage=1,
        technical_normalized=67.5,
    )
    a = CandidateAssessment(
        security_id=1,
        symbol="ABC",
        profile="CORE",
        setup="CORE_EMA20_PULLBACK",
        state="TECHNICAL_CONFIRMATION",
        score_contract="TEST",
        signal_session="2026-10-15",
        phase="EARLY_REVERSAL",
        score=score,
        observation_id=10,
    )
    return ScanReport(
        expected_session="2026-10-15",
        strategy_version="TEST",
        assessments=[a],
        evaluated=1,
        persisted=1,
    )


def test_manifest_identity_reuse_and_verified_payload(tmp_path):
    root = tmp_path / ".traderadar"
    report = sample()
    kwargs = dict(
        project_root=tmp_path, configuration={"version": 1}, source_fingerprints={"10": "abc"}
    )
    first = persist_scan(
        report, root, now=datetime.fromisoformat("2026-10-16T10:00:00-04:00"), **kwargs
    )
    report.persisted, report.reused = 0, 1
    second = persist_scan(
        report, root, now=datetime.fromisoformat("2026-10-16T11:00:00-04:00"), **kwargs
    )
    assert first == second
    assert first.created_at.hour == 10
    manifest, loaded = load_scan(root, first.scan_id)
    ranking = build_ranking_report(loaded.assessments, manifest=manifest)
    assert ranking.rows[0]["old_points"] == 54
    assert ranking.rows[0]["ranking_score"] == pytest.approx(56.4)
    result = write_ranking_report(ranking, root)
    rows = list(csv.DictReader((root / "reports" / ranking.report_id / "components.csv").open()))
    assert rows[0]["category"] == "EMA location"
    assert sum(float(r["maximum_points"]) for r in rows) == 80
    assert result == write_ranking_report(ranking, root)
    target = root / "reports" / first.scan_id / "scan.json"
    raw = json.loads(target.read_text())
    raw["evaluated"] = 999
    target.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="integrity"):
        load_scan(root, first.scan_id)


def test_export_paths_and_unknown_categories_fail_closed(tmp_path):
    report = sample()
    root = tmp_path / ".traderadar"
    manifest = persist_scan(
        report, root, project_root=tmp_path, configuration={}, source_fingerprints={}
    )
    ranking = build_ranking_report(report.assessments, manifest=manifest)
    with pytest.raises(ValueError, match="inside"):
        write_ranking_report(ranking, root, tmp_path / "escape")
    report.assessments[0].score.components[0].name = "new_unmapped_metric"
    with pytest.raises(ValueError, match="Unmapped"):
        build_ranking_report(report.assessments, manifest=manifest)
    with pytest.raises(ValueError, match="timezone"):
        persist_scan(
            report,
            root,
            project_root=tmp_path,
            configuration={},
            source_fingerprints={},
            now=datetime(2026, 10, 16),
        )
