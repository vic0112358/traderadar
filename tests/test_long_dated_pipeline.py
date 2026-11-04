"""Early cached option gates must precede expensive history and indicator work."""

import pytest
from test_ingestion import DAY, NOW
from test_ingestion import service as ingestion_fixture
from test_staged_ingestion import provider

from traderadar.features.service import FeatureService
from traderadar.strategies.contracts import ScanState
from traderadar.strategies.service import LongCallScanService


class Gate:
    def __init__(self, status):
        self.state = status
        self.revision = 1
        self.refreshed = []

    def statuses(self, ids, *, asof=None):
        return {
            sid: {
                "status": self.state,
                "reasons": ["observed_coverage"],
                "evidence_id": self.revision,
            }
            for sid in ids
        }

    def refresh_many(self, securities, *, now=None, force=False):
        self.refreshed.extend(securities)
        return self.statuses([sid for sid, _, _ in securities])


@pytest.fixture
def cached():
    svc, sessions, _ = ingestion_fixture.__wrapped__()
    calls = []
    provider(svc, calls)
    svc.sync(["AAA"])  # Preserve old full history even when the option gate later blocks it.
    return svc, sessions, calls


@pytest.mark.parametrize("status", ["FAIL", "UNKNOWN"])
def test_ingestion_refreshes_after_basic_before_deep(cached, monkeypatch, status):
    svc, _, _ = cached
    gate = Gate(status)
    svc.option_gate = gate
    original = svc._sync_stage
    stages = []

    def stage(*args, **kwargs):
        stages.append(kwargs["stage"])
        assert kwargs["stage"] != "deep"
        return original(*args, **kwargs)

    monkeypatch.setattr(svc, "_sync_stage", stage)
    result = svc.sync(["AAA"])
    assert stages == ["recent"]
    assert gate.refreshed[0][1:] == ("AAA", 20)
    assert result["option_gate"]["excluded"] == ["AAA"]
    assert result["option_gate"]["counts"] == {status: 1}
    assert svc.cache_status(["AAA"])["symbols"][0]["coverage_start"] < str(DAY.replace(year=2025))


def test_force_deep_override_preserves_gate(cached, monkeypatch):
    svc, _, _ = cached
    svc.option_gate = Gate("FAIL")
    original = svc._sync_stage
    stages = []

    def stage(*args, **kwargs):
        stages.append(kwargs["stage"])
        return original(*args, **kwargs)

    monkeypatch.setattr(svc, "_sync_stage", stage)
    result = svc.sync(["AAA"], force_deep=True)
    assert stages == ["recent", "deep"]
    assert result["option_gate"]["bypassed"] == ["AAA"]
    assert result["option_gate"]["evidence"][1]["status"] == "FAIL"


@pytest.mark.parametrize("status", ["FAIL", "UNKNOWN"])
@pytest.mark.parametrize("symbols", [None, ["AAA"]])
def test_features_skip_before_full_history(cached, monkeypatch, status, symbols):
    svc, sessions, _ = cached
    feature = FeatureService(sessions, svc.calendar, clock=lambda: NOW, option_gate=Gate(status))
    for method in ("_bars", "_prepared"):
        monkeypatch.setattr(feature, method, lambda *a, **k: pytest.fail("expensive feature work"))
    result = feature.compute(symbols)
    assert result["failed"] == result["computed"] == 0
    assert result["skipped"] == 1
    assert result["skips"][0]["option_gate"]["status"] == status
    assert feature.status(["AAA"])["symbols"][0]["status"] == "SKIPPED"


def test_pass_and_generic_escape_hatches(cached):
    svc, sessions, _ = cached
    feature = FeatureService(sessions, svc.calendar, clock=lambda: NOW, option_gate=Gate("PASS"))
    assert feature.compute(["AAA"])["computed"] == 1
    feature.option_gate = Gate("FAIL")
    assert feature.compute(all_cached=True)["unfiltered"]
    assert feature.compute(all_cached=True)["skipped"] == 0
    generic = FeatureService(sessions, svc.calendar, clock=lambda: NOW)
    assert generic.compute(["AAA"])["failed"] == 0


@pytest.mark.parametrize("status", ["FAIL", "UNKNOWN"])
def test_offline_scan_blocks_old_cached_history_and_freezes_gate(cached, monkeypatch, status):
    svc, sessions, _ = cached
    gate = Gate(status)
    scan = LongCallScanService(sessions, svc.calendar, clock=lambda: NOW, option_gate=gate)
    monkeypatch.setattr(scan.features, "_bars", lambda *a, **k: pytest.fail("full bars"))
    monkeypatch.setattr(scan, "_resolve", lambda *a, **k: pytest.fail("feature resolution"))
    monkeypatch.setattr(gate, "refresh_many", lambda *a, **k: pytest.fail("options network"))
    report = scan.scan(["AAA"])
    assert not report.errors and len(report.assessments) == 6
    assert all(a.state == ScanState.NOT_EVALUABLE for a in report.assessments)
    assert all("LONG_DATED_OPTIONS_" + status in a.reasons for a in report.assessments)
    assert report.persisted == 6
    assert scan.scan(["AAA"]).reused == 6
    gate.revision = 2
    assert scan.scan(["AAA"]).persisted == 6
    default = scan.scan()
    assert not default.assessments and not default.errors
    assert default.counts["option_gate_excluded"] == 1


def test_passing_gate_precedes_deep_and_offline_scan_resolution(cached, monkeypatch):
    svc, sessions, _ = cached
    gate = Gate("PASS")
    svc.option_gate = gate
    original = svc._sync_stage

    def stage(*args, **kwargs):
        if kwargs["stage"] == "deep":
            assert gate.refreshed
        return original(*args, **kwargs)

    monkeypatch.setattr(svc, "_sync_stage", stage)
    assert not svc.sync(["AAA"])["option_gate"]["excluded"]
    scan = LongCallScanService(sessions, svc.calendar, clock=lambda: NOW, option_gate=gate)
    resolved = []

    def resolve(session, sid, bars, frame, now, expected):
        resolved.append(frame)
        return None, "MISSING_FEATURES"

    monkeypatch.setattr(scan, "_resolve", resolve)
    monkeypatch.setattr(gate, "refresh_many", lambda *a, **k: pytest.fail("options network"))
    report = scan.scan(["AAA"])
    assert not report.errors and report.evaluated == 6
    assert resolved == ["1d"]
    assert report.counts["option_gate_excluded"] == 0
