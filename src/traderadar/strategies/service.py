"""Offline current-feature resolution and per-security transactional scans."""

from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from traderadar.features import repository as features
from traderadar.features.contracts import FeatureBar, FeatureConfig, FeatureSnapshot, Timeframe
from traderadar.features.engine import configuration_fingerprint, input_fingerprint
from traderadar.features.service import FeatureService
from traderadar.strategies import repository as store
from traderadar.strategies.config import LongCallConfig
from traderadar.strategies.contracts import (
    CandidateAssessment,
    ScanReport,
    ScanState,
    SetupType,
    StrategyInput,
)
from traderadar.strategies.eligibility import drawdown_eligibility
from traderadar.strategies.long_call import evaluate_long_call
from traderadar.strategies.scoring import rank_key


class LongCallScanService:
    def __init__(
        self,
        session_factory: Callable[[], AbstractContextManager[Session]],
        calendar: Any,
        *,
        config: LongCallConfig | None = None,
        feature_config: FeatureConfig | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(ZoneInfo("America/New_York")),
        provider: str = "yfinance",
        eligibility_settings: dict[str, Any] | None = None,
        option_gate: Any = None,
    ):
        self.sessions, self.calendar, self.clock = session_factory, calendar, clock
        self.config = config or LongCallConfig()
        self.features = FeatureService(
            session_factory,
            calendar,
            config=feature_config,
            clock=clock,
            provider=provider,
            eligibility_settings=eligibility_settings,
            option_gate=option_gate,
        )
        self.provider = provider

    def _resolve(
        self,
        session: Session,
        sid: int,
        bars: list[Any],
        frame: Timeframe,
        now: datetime,
        expected: date,
    ) -> tuple[Any, str | None]:
        inputs = self.features._prepared(bars, frame, now)
        frame_expected = self.features._expected(frame, expected)
        if not inputs:
            return None, "MISSING_FEATURES: run data sync and features compute"
        config = self.features.config.model_copy(update={"timeframe": frame})
        if inputs[-1].session_date != frame_expected:
            return None, "STALE_FEATURES: run data sync and features compute"
        saved = features.matching(
            session,
            sid,
            self.provider,
            frame,
            frame_expected,
            configuration_fingerprint(config),
            input_fingerprint(
                inputs, config, calendar=self.calendar, daily_bars=bars if frame == "1w" else None
            ),
        )
        if saved is None:
            state = (
                "OUTDATED_FEATURES"
                if features.latest(session, sid, self.provider, frame)
                else "MISSING_FEATURES"
            )
            return None, state + ": run features compute"
        return saved, None

    def scan(
        self,
        symbols: Sequence[str] | None = None,
        *,
        weekly_context: bool = False,
        limit: int | None = None,
        profile: str = "all",
        setups: Sequence[str | SetupType] | None = None,
    ) -> ScanReport:
        if limit is not None and limit <= 0:
            raise ValueError("limit must be positive")
        profile = profile.upper()
        if profile not in {"ALL", "CORE", "TACTICAL"}:
            raise ValueError("profile must be core, tactical or all")
        requested = {SetupType(s) for s in setups} if setups else None
        if (
            requested
            and profile != "ALL"
            and any(not s.value.startswith(profile + "_") for s in requested)
        ):
            raise ValueError("setup does not belong to selected profile")
        selected, errors, context, skips = self.features._select(symbols, False)
        if symbols is not None:
            selected.extend((row["security_id"], row["symbol"]) for row in skips)
        now = self.features._now()
        expected = self.calendar.latest_completed_session(now)
        report = ScanReport(
            expected_session=expected, strategy_version=self.config.strategy_version, errors=errors
        )
        for sid, symbol in selected:
            try:
                with self.sessions() as session:
                    eligibility = context.get(sid, {})
                    gate = eligibility.get("option_gate")
                    blocked = gate is not None and gate.get("status") != "PASS"
                    if blocked:
                        assert gate is not None
                        bars = []
                        daily = weekly = None
                        reason = "LONG_DATED_OPTIONS_" + gate.get("status", "UNKNOWN")
                        weekly_reason = None
                        drawdown = {"status": "UNKNOWN", "reasons": [reason]}
                    else:
                        bars = self.features._bars(session, sid, expected)
                        daily, reason = self._resolve(session, sid, bars, "1d", now, expected)
                        weekly, weekly_reason = (
                            self._resolve(session, sid, bars, "1w", now, expected)
                            if weekly_context
                            else (None, None)
                        )
                        drawdown = drawdown_eligibility(
                            bars, self.calendar, expected, self.config.max_52week_drawdown_pct
                        )
                    # Detector history is bounded; dependency verification uses full cached history.
                    span = max(self.config.pullback_lookback, self.config.resistance_lookback) + 1
                    scheduled = self.calendar.sessions(
                        expected - timedelta(days=span * 3 + 14), expected
                    )[-span:]
                    by_date = {bar.session_date: bar for bar in bars}
                    bounded = (
                        []
                        if blocked
                        else [
                            by_date.get(day)
                            or FeatureBar(
                                session_date=day,
                                open=None,
                                high=None,
                                low=None,
                                close=None,
                                volume=None,
                                provider=self.provider,
                            )
                            for day in scheduled
                        ]
                    )
                    inputs = StrategyInput(
                        security_id=sid,
                        symbol=symbol,
                        signal_session=expected,
                        daily=FeatureSnapshot.model_validate(features.payload_of(daily))
                        if daily
                        else None,
                        weekly=FeatureSnapshot.model_validate(features.payload_of(weekly))
                        if weekly
                        else None,
                        daily_feature_id=daily.id if daily else None,
                        weekly_feature_id=weekly.id if weekly else None,
                        bars=bounded,
                        eligibility_pass=not blocked and bool(eligibility.get("eligible", False)),
                        eligibility_evidence={
                            **eligibility.get(
                                "basic_eligibility",
                                {"status": "UNKNOWN", "reasons": ["INACTIVE_OR_UNKNOWN_SECURITY"]},
                            ),
                            **({"option_gate": gate} if gate is not None else {}),
                            "drawdown_52w": drawdown,
                        },
                        reasons=[reason] if reason else [],
                        warnings=["WEEKLY_" + weekly_reason] if weekly_reason else [],
                        observed_at=now,
                    )
                    assessments = [
                        a
                        for a in evaluate_long_call(inputs, self.config)
                        if (profile == "ALL" or a.profile.value == profile)
                        and (requested is None or a.setup in requested)
                    ]
                    # Observation identity excludes scan timestamp and volatile cache diagnostics.
                    evidence = inputs.model_dump(
                        mode="json", exclude={"observed_at", "daily", "weekly"}
                    )
                    evidence["bars"] = [
                        bar.model_dump(mode="json", exclude={"fetched_at"}) for bar in bounded
                    ]
                    evidence["daily_dependency"] = daily.input_fingerprint if daily else None
                    evidence["weekly_dependency"] = weekly.input_fingerprint if weekly else None
                    stable_evidence = dict(evidence)
                    stable_evidence["eligibility_evidence"] = {
                        k: v for k, v in inputs.eligibility_evidence.items() if k != "assessed_at"
                    }
                    dependency = store.fingerprint(stable_evidence)
                    persisted = reused = 0
                    for assessment in assessments:
                        payload = {
                            "assessment": assessment.model_dump(mode="json"),
                            "inputs": evidence,
                            "daily_snapshot": features.payload_of(daily) if daily else None,
                            "weekly_snapshot": features.payload_of(weekly) if weekly else None,
                            "strategy_config": self.config.model_dump(mode="json"),
                        }
                        row, added = store.save(
                            session,
                            security_id=sid,
                            profile=assessment.profile.value,
                            setup=assessment.setup.value,
                            strategy_version=self.config.strategy_version,
                            config_fingerprint=self.config.fingerprint,
                            signal_session=expected,
                            input_fingerprint=store.fingerprint(
                                {
                                    "dependencies": dependency,
                                    "outcome": assessment.model_dump(
                                        mode="json", exclude={"candidate_id", "observation_id"}
                                    ),
                                }
                            ),
                            observed_at=now,
                            state=assessment.state.value,
                            daily_feature_id=daily.id if daily else None,
                            weekly_feature_id=weekly.id if weekly else None,
                            reconstructed=assessment.reconstructed,
                            payload=payload,
                        )
                        # Reuse the frozen result instead of silently replacing old evidence.
                        frozen = CandidateAssessment.model_validate(row.payload["assessment"])
                        frozen.candidate_id, frozen.observation_id = row.candidate_id, row.id
                        assessments[assessments.index(assessment)] = frozen
                        persisted += added
                        reused += not added
                report.assessments.extend(assessments)
                report.evaluated += len(assessments)
                report.persisted += persisted
                report.reused += reused
            except Exception as exc:
                report.errors.append(
                    {"symbol": symbol, "security_id": sid, "error": str(exc), "status": "FAILED"}
                )
        for assessment in report.assessments:
            if (
                assessment.state in {ScanState.DEVELOPING, ScanState.TECHNICAL_CONFIRMATION}
                and assessment.score is not None
            ):
                group = assessment.profile.value + ":" + assessment.score_contract
                report.ranked_candidates.setdefault(group, []).append(assessment)
        for group, candidates in report.ranked_candidates.items():
            candidates.sort(key=rank_key)
            if limit is not None:
                report.ranked_candidates[group] = candidates[:limit]
        report.counts = {
            "option_gate_excluded": len(skips),
            "option_gate_exclusions": skips,
            "states": dict(Counter(a.state.value for a in report.assessments)),
            "profiles": dict(Counter(a.profile.value for a in report.assessments)),
            "setups": dict(Counter(a.setup.value for a in report.assessments)),
        }
        return report
