"""Offline, per-security transactional feature computation and saved-result status."""

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from datetime import date, datetime, timedelta
from typing import Any, cast
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from traderadar.db import repository as cache
from traderadar.db.models import serialize_timestamp
from traderadar.features import repository as store
from traderadar.features.contracts import FeatureBar, FeatureConfig, Timeframe
from traderadar.features.engine import (
    compute_series,
    configuration_fingerprint,
    input_fingerprint,
)
from traderadar.features.timeframes import aggregate_weekly
from traderadar.ingestion import IngestionService


class FeatureService:
    def __init__(
        self,
        session_factory: Callable[[], AbstractContextManager[Session]],
        calendar: Any,
        *,
        config: FeatureConfig | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(ZoneInfo("America/New_York")),
        provider: str = "yfinance",
        eligibility_settings: dict[str, Any] | None = None,
        option_gate: Any = None,
    ):
        self.option_gate = option_gate
        self.sessions, self.calendar, self.clock = session_factory, calendar, clock
        self.config, self.provider = config or FeatureConfig(), provider
        self.eligibility = IngestionService(
            session_factory, None, None, calendar, clock=clock, **(eligibility_settings or {})
        )
        self.eligibility.provider = provider

    def _now(self) -> datetime:
        now = self.clock()
        serialize_timestamp(now)
        return now

    @staticmethod
    def _timeframes(timeframe: str) -> list[Timeframe]:
        if timeframe in ("daily", "1d"):
            return ["1d"]
        if timeframe in ("weekly", "1w"):
            return ["1w"]
        if timeframe == "both":
            return ["1d", "1w"]
        raise ValueError("Timeframe must be daily, weekly or both")

    def _select(
        self, symbols: Iterable[str] | None, all_cached: bool
    ) -> tuple[
        list[tuple[int, str]], list[dict[str, Any]], dict[int, dict[str, Any]], list[dict[str, Any]]
    ]:
        if symbols is not None and all_cached:
            raise ValueError("--all-cached cannot be combined with --symbol")
        context: dict[int, dict[str, Any]] = {}
        errors: list[dict[str, Any]] = []
        with self.sessions() as session:
            securities = cache.list_securities(session, active_only=symbols is None)
            if symbols is not None:
                selected = []
                for symbol in sorted({s.strip().upper() for s in symbols}):
                    matches = [s for s in securities if s.symbol == symbol]
                    if len(matches) != 1:
                        errors.append(
                            {
                                "symbol": symbol,
                                "error": "Ambiguous symbol" if matches else "Unknown symbol",
                                "status": "FAILED",
                            }
                        )
                    else:
                        selected.extend(matches)
            else:
                context = {
                    row["security_id"]: row for row in self.eligibility.cache_status()["symbols"]
                }
                selected = [
                    s
                    for s in securities
                    if all_cached or context.get(s.id, {}).get("eligible", False)
                ]
            result = [
                (s.id, s.symbol)
                for s in selected
                if symbols is not None or cache.get_latest_bar_date(session, s.id, self.provider)
            ]
            active_symbols = [s.symbol for s in selected if s.listing_status == "ACTIVE"]
        if symbols is not None:
            if active_symbols:
                context = {
                    row["security_id"]: row
                    for row in self.eligibility.cache_status(active_symbols)["symbols"]
                }
        skips = []
        if self.option_gate is not None:
            evidence = self.option_gate.statuses([sid for sid, _ in result], asof=self._now())
            allowed = []
            for sid, symbol in result:
                gate = evidence.get(
                    sid, {"status": "UNKNOWN", "reasons": ["MISSING_OPTION_EVIDENCE"]}
                )
                context.setdefault(sid, {})["option_gate"] = gate
                if all_cached or gate["status"] == "PASS":
                    allowed.append((sid, symbol))
                else:
                    skips.append(
                        {
                            "security_id": sid,
                            "symbol": symbol,
                            "status": "SKIPPED",
                            "reason": "LONG_DATED_OPTIONS_NOT_PASS",
                            "option_gate": gate,
                        }
                    )
            result = allowed
        return result, errors, context, skips

    def _bars(self, session: Session, sid: int, expected: date) -> list[FeatureBar]:
        return [
            FeatureBar(
                session_date=b.date,
                open=b.open,
                high=b.high,
                low=b.low,
                close=b.close,
                volume=b.volume,
                adjusted_close=b.adjusted_close,
                dividends=b.dividends,
                splits=b.splits,
                provider=b.provider,
                fetched_at=datetime.fromisoformat(b.fetched_at),
                receipt_id=b.receipt_id,
            )
            for b in cache.get_cached_bars(session, sid, self.provider, end=expected)
        ]

    def _prepared(
        self, bars: list[FeatureBar], timeframe: Timeframe, now: datetime
    ) -> list[FeatureBar]:
        return (
            aggregate_weekly(bars, calendar=self.calendar, now=now) if timeframe == "1w" else bars
        )

    def _expected(self, timeframe: Timeframe, daily_expected: date) -> date:
        if timeframe == "1d":
            return daily_expected
        monday = daily_expected - timedelta(days=daily_expected.weekday())
        while True:
            sessions = self.calendar.sessions(monday, monday + timedelta(days=6))
            if sessions and sessions[-1] <= daily_expected:
                return cast(date, sessions[-1])
            monday -= timedelta(days=7)

    def compute(
        self,
        symbols: Iterable[str] | None = None,
        *,
        all_cached: bool = False,
        since: date | None = None,
        timeframe: str = "daily",
    ) -> dict[str, Any]:
        frames = self._timeframes(timeframe)
        selected, errors, context, skips = self._select(symbols, all_cached)
        now = self._now()
        expected = self.calendar.latest_completed_session(now)
        results = errors.copy()
        for sid, symbol in selected:
            try:
                with self.sessions() as session:
                    bars = self._bars(session, sid, expected)
                    if not bars:
                        raise ValueError("No cached completed bars")
                    frame_results = []
                    for frame in frames:
                        inputs = self._prepared(bars, frame, now)
                        config = self.config.model_copy(update={"timeframe": frame})
                        frame_expected = self._expected(frame, expected)
                        saved = (
                            store.matching(
                                session,
                                sid,
                                self.provider,
                                frame,
                                inputs[-1].session_date,
                                configuration_fingerprint(config),
                                input_fingerprint(
                                    inputs,
                                    config,
                                    calendar=self.calendar,
                                    daily_bars=bars if frame == "1w" else None,
                                ),
                            )
                            if inputs
                            else None
                        )
                        if (
                            inputs
                            and saved
                            and since is None
                            and saved.session_date == inputs[-1].session_date
                            and saved.config_fingerprint == configuration_fingerprint(config)
                            and saved.input_fingerprint
                            == input_fingerprint(
                                inputs,
                                config,
                                calendar=self.calendar,
                                daily_bars=bars if frame == "1w" else None,
                            )
                        ):
                            frame_results.append(
                                {
                                    "timeframe": frame,
                                    "expected_session": frame_expected.isoformat(),
                                    "stale": saved.session_date != frame_expected,
                                    "computed_rows": 0,
                                    "reused_rows": 1,
                                    "partial": any(
                                        value["status"] != "READY"
                                        for value in store.payload_of(saved)["values"].values()
                                    ),
                                    "latest_session": saved.session_date.isoformat(),
                                }
                            )
                            continue
                        materialized = store.materialized_dates(session, sid, self.provider, frame)
                        targets = materialized | ({inputs[-1].session_date} if inputs else set())
                        if since is not None:
                            targets |= {
                                bar.session_date for bar in inputs if bar.session_date >= since
                            }
                        snapshots = compute_series(
                            inputs,
                            config,
                            calendar=self.calendar,
                            output_dates=targets,
                            daily_bars=bars if frame == "1w" else None,
                        )
                        written = reused = 0
                        for snapshot in snapshots:
                            if snapshot.session_date not in targets:
                                continue
                            snapshot = snapshot.model_copy(
                                update={"security_id": sid, "computed_at": now}
                            )
                            added = store.save(
                                session,
                                security_id=sid,
                                provider=self.provider,
                                timeframe=frame,
                                session_date=snapshot.session_date,
                                version=snapshot.calculation_version,
                                config_fingerprint=snapshot.configuration_fingerprint,
                                input_fingerprint=snapshot.input_fingerprint,
                                computed_at=serialize_timestamp(now),
                                payload=snapshot.model_dump(mode="json"),
                            )
                            written += added
                            reused += not added
                        partial = not snapshots or any(
                            v.status != "READY" for v in snapshots[-1].values.values()
                        )
                        frame_results.append(
                            {
                                "timeframe": frame,
                                "expected_session": frame_expected.isoformat(),
                                "stale": not snapshots
                                or snapshots[-1].session_date != frame_expected,
                                "computed_rows": written,
                                "reused_rows": reused,
                                "partial": partial,
                                "latest_session": snapshots[-1].session_date.isoformat()
                                if snapshots
                                else None,
                            }
                        )
                    results.append(
                        {
                            "symbol": symbol,
                            "security_id": sid,
                            "status": "OK",
                            "timeframes": frame_results,
                            "context": context.get(sid),
                        }
                    )
            except Exception as exc:
                results.append(
                    {"symbol": symbol, "security_id": sid, "status": "FAILED", "error": str(exc)}
                )
        successful = [r for r in results if r["status"] == "OK"]
        return {
            "expected_session": expected.isoformat(),
            "selected": len(selected) + len(errors) + len(skips),
            "skipped": len(skips),
            "skips": skips,
            "unfiltered": all_cached,
            "computed": sum(any(f["computed_rows"] for f in r["timeframes"]) for r in successful),
            "reused": sum(
                all(not f["computed_rows"] and f["reused_rows"] for f in r["timeframes"])
                for r in successful
            ),
            "partial": sum(any(f["partial"] for f in r["timeframes"]) for r in successful),
            "failed": len(results) - len(successful),
            "symbols": results,
        }

    def status(
        self, symbols: Iterable[str] | None = None, *, timeframe: str = "daily"
    ) -> dict[str, Any]:
        """Inspect saved observations and dependencies without calculating indicators."""
        frames = self._timeframes(timeframe)
        selected, errors, context, skips = self._select(symbols, True if symbols is None else False)
        now = self._now()
        expected = self.calendar.latest_completed_session(now)
        results = errors.copy() + skips
        for sid, symbol in selected:
            gate = context.get(sid, {}).get("option_gate")
            if gate is not None and gate.get("status") != "PASS":
                results.append(
                    {
                        "symbol": symbol,
                        "security_id": sid,
                        "status": "SKIPPED",
                        "reason": "LONG_DATED_OPTIONS_NOT_PASS",
                        "context": context.get(sid),
                        "option_gate": gate,
                    }
                )
                continue
            try:
                with self.sessions() as session:
                    bars = self._bars(session, sid, expected)
                    frame_results = []
                    for frame in frames:
                        saved = store.latest(session, sid, self.provider, frame)
                        inputs = self._prepared(bars, frame, now)
                        config = self.config.model_copy(update={"timeframe": frame})
                        frame_expected = self._expected(frame, expected)
                        if inputs:
                            saved = (
                                store.matching(
                                    session,
                                    sid,
                                    self.provider,
                                    frame,
                                    inputs[-1].session_date,
                                    configuration_fingerprint(config),
                                    input_fingerprint(
                                        inputs,
                                        config,
                                        calendar=self.calendar,
                                        daily_bars=bars if frame == "1w" else None,
                                    ),
                                )
                                or saved
                            )
                        outdated = bool(
                            saved
                            and (
                                not inputs
                                or inputs[-1].session_date != saved.session_date
                                or saved.config_fingerprint != configuration_fingerprint(config)
                                or saved.input_fingerprint
                                != input_fingerprint(
                                    inputs,
                                    config,
                                    calendar=self.calendar,
                                    daily_bars=bars if frame == "1w" else None,
                                )
                            )
                        )
                        frame_results.append(
                            {
                                "timeframe": frame,
                                "expected_session": frame_expected.isoformat(),
                                "stale": not inputs or inputs[-1].session_date != frame_expected,
                                "status": "MISSING"
                                if saved is None
                                else "OUTDATED"
                                if outdated
                                else "CURRENT",
                                "outdated": outdated,
                                "latest_session": saved.session_date.isoformat() if saved else None,
                                "actual_latest_session": inputs[-1].session_date.isoformat()
                                if inputs
                                else None,
                                "snapshot": store.payload_of(saved) if saved else None,
                            }
                        )
                    results.append(
                        {
                            "symbol": symbol,
                            "security_id": sid,
                            "status": "OK",
                            "context": context.get(sid),
                            "timeframes": frame_results,
                        }
                    )
            except Exception as exc:
                results.append({"symbol": symbol, "status": "FAILED", "error": str(exc)})
        return {
            "expected_session": expected.isoformat(),
            "symbols": results,
            "failed": sum(r["status"] == "FAILED" for r in results),
        }
