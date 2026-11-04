"""Injected, transactional orchestration of the broad daily-price cache."""

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import asdict
from datetime import date, datetime, timedelta
from time import sleep as default_sleep
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.db import repository as store
from traderadar.db.models import RefreshLog, UniverseMembership


class IngestionService:
    def __init__(
        self,
        session_factory: Callable[[], AbstractContextManager[Session]],
        universe_provider: Any,
        bar_provider: Any,
        calendar: Any,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(ZoneInfo("America/New_York")),
        sleep: Callable[[float], None] = default_sleep,
        bootstrap_years: int = 2,
        batch_size: int = 50,
        overlap_days: int = 10,
        retry_attempts: int = 3,
        retry_backoff_seconds: float = 1,
        reconciliation_days: int = 30,
        refresh_ttl_seconds: int = 3600,
        min_price: float = 10,
        min_average_volume: int = 1_000_000,
        min_history_sessions: int = 250,
        recent_window_days: int = 90,
        recent_extension_days: int = 180,
        exclude_leveraged_inverse_etfs: bool = True,
        option_gate: Any = None,
    ) -> None:
        if (
            min(bootstrap_years, batch_size, overlap_days, retry_attempts, reconciliation_days) < 1
            or min(retry_backoff_seconds, refresh_ttl_seconds) < 0
        ):
            raise ValueError("Ingestion limits must be positive; backoff/TTL cannot be negative")
        self.option_gate = option_gate
        self.sessions = session_factory
        self.universe = universe_provider
        self.prices = bar_provider
        self.calendar = calendar
        self.clock, self.sleep = clock, sleep
        self.bootstrap_years, self.batch_size = bootstrap_years, batch_size
        self.overlap_days, self.retry_attempts = overlap_days, retry_attempts
        self.backoff, self.reconciliation_days = retry_backoff_seconds, reconciliation_days
        if min_price < 0 or min_average_volume < 0 or min_history_sessions < 1:
            raise ValueError("Eligibility thresholds must be nonnegative and history positive")
        if recent_window_days < 1 or recent_extension_days < recent_window_days:
            raise ValueError("Recent extension must be at least the positive recent window")
        self.recent_window_days = recent_window_days
        self.recent_extension_days = recent_extension_days
        self.min_price = min_price
        self.min_average_volume = min_average_volume
        self.min_history_sessions = min_history_sessions
        self.exclude_leveraged_inverse_etfs = exclude_leveraged_inverse_etfs
        self.ttl = refresh_ttl_seconds
        self.provider = getattr(bar_provider, "name", "yfinance")

    def _now(self) -> datetime:
        now = self.clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Clock must return a timezone-aware datetime")
        return now.astimezone(ZoneInfo("America/New_York"))

    def _retry(self, operation: Callable[[], Any]) -> Any:
        for attempt in range(self.retry_attempts):
            try:
                return operation()
            except Exception:
                if attempt + 1 == self.retry_attempts:
                    raise
                self.sleep(self.backoff * 2**attempt)
        raise AssertionError("unreachable")

    def update_universe(self) -> dict[str, Any]:
        records = self._retry(self.universe.fetch_listings)
        if not records:
            raise ValueError("Refusing an empty universe snapshot")
        with self.sessions() as session:
            result = store.apply_listings(
                session,
                records,
                source=getattr(self.universe, "name", "nasdaq_trader"),
                fetched_at=self._now(),
                complete=True,
            )
            return asdict(result)

    def _securities(
        self, session: Session, symbols: Iterable[str] | None, *, allow_ambiguous: bool = False
    ) -> list[Any]:
        securities = store.list_securities(session, active_only=True)
        if symbols is None:
            return securities
        wanted = {symbol.strip().upper() for symbol in symbols}
        selected = [security for security in securities if security.symbol in wanted]
        missing = wanted - {security.symbol for security in selected}
        if missing:
            raise ValueError(f"Unknown or inactive symbols: {', '.join(sorted(missing))}")
        if not allow_ambiguous and len(selected) != len(wanted):
            raise ValueError("Ambiguous symbols require an unambiguous universe identity")
        return selected

    def _logs(self, session: Session, security_id: int) -> list[RefreshLog]:
        return list(
            session.scalars(
                select(RefreshLog)
                .where(
                    RefreshLog.security_id == security_id,
                    RefreshLog.provider == self.provider,
                )
                .order_by(RefreshLog.id.desc())
            )
        )

    def _sync_stage(
        self,
        symbols: Iterable[str] | None = None,
        *,
        reconcile: bool = False,
        stage: str = "deep",
        window_days: int | None = None,
    ) -> dict[str, Any]:
        now = self._now()
        expected = self.calendar.latest_completed_session(now)
        try:
            bootstrap = expected.replace(year=expected.year - self.bootstrap_years)
        except ValueError:  # Leap day.
            bootstrap = expected.replace(year=expected.year - self.bootstrap_years, day=28)
        if window_days is not None:
            bootstrap = expected - timedelta(days=window_days)
        plans: dict[date, list[tuple[int, str, bool]]] = {}
        result: dict[str, Any] = {
            "expected_session": expected.isoformat(),
            "synced": [],
            "skipped": [],
            "failed": {},
            "overlap_calendar_days": self.overlap_days,
        }
        with self.sessions() as session:
            securities = self._securities(session, symbols)
            counts = Counter(security.symbol for security in securities)
            for security in securities:
                if counts[security.symbol] > 1:
                    result["failed"][security.symbol] = "Ambiguous active security identity"
                    continue
                latest = store.get_latest_bar_date(session, security.id, self.provider)
                cached_dates = {
                    bar.date
                    for bar in store.get_cached_bars(session, security.id, self.provider)
                    if bootstrap <= bar.date <= expected
                }
                gaps = (
                    set(self.calendar.sessions(min(cached_dates), expected)) - cached_dates
                    if cached_dates
                    else set()
                )
                all_logs = self._logs(session, security.id)
                logs = [log for log in all_logs if log.stage == stage]
                if stage == "recent" and not logs and len(cached_dates) >= 30:
                    logs = [log for log in all_logs if log.stage == "deep"]
                last = logs[0] if logs else None
                successful = [log for log in logs if log.state == "success"]
                full = next(
                    (
                        log
                        for log in successful
                        if log.requested_start is not None and log.requested_start <= bootstrap
                    ),
                    None,
                )
                due = (
                    reconcile
                    or latest is None
                    or full is None
                    or now - datetime.fromisoformat(full.fetched_at)
                    >= timedelta(days=self.reconciliation_days)
                )
                if (
                    not reconcile
                    and last is not None
                    and last.state == "success"
                    and latest == expected
                    and now - datetime.fromisoformat(last.fetched_at) < timedelta(seconds=self.ttl)
                    and not due
                    and not gaps
                ):
                    result["skipped"].append(security.symbol)
                    continue
                start = (
                    bootstrap
                    if due or latest is None
                    else max(bootstrap, latest - timedelta(days=self.overlap_days))
                )
                if gaps:
                    start = min(start, min(gaps) - timedelta(days=self.overlap_days))
                plans.setdefault(start, []).append((security.id, security.symbol, due))
        end = expected + timedelta(days=1)  # Provider end is exclusive.
        for start, members in plans.items():
            for offset in range(0, len(members), self.batch_size):
                pending = members[offset : offset + self.batch_size]
                for attempt in range(self.retry_attempts):
                    failures: list[tuple[int, str, bool]] = []
                    try:
                        batch = self.prices.fetch_daily_bars([m[1] for m in pending], start, end)
                        errors = batch.errors
                    except Exception as exc:
                        batch, errors = None, {m[1]: str(exc) for m in pending}
                    receipt_ids: dict[str, int] = {}
                    if batch is not None and getattr(batch, "receipts", None):
                        from pathlib import Path

                        from traderadar.data_quality.repository import record_receipt
                        from traderadar.data_quality.storage import ArtifactStore

                        artifacts = getattr(self.prices, "artifacts", None) or ArtifactStore(
                            Path(".traderadar/diagnostics")
                        )
                        with self.sessions() as session:
                            identities = {symbol: sid for sid, symbol, _ in pending}
                            for receipt in batch.receipts:
                                saved = record_receipt(
                                    session,
                                    receipt,
                                    artifacts,
                                    security_id=identities.get(receipt.symbol_requested),
                                    stage=stage,
                                )
                                receipt_ids[receipt.symbol_requested] = saved.id
                    for security_id, symbol, full_refresh in pending:
                        try:
                            if symbol in errors:
                                raise ValueError(errors[symbol])
                            bars = batch.bars.get(symbol, []) if batch is not None else []
                            bars = [bar for bar in bars if start <= bar.session_date <= expected]
                            if not bars:
                                raise ValueError("Provider returned no completed-session bars")
                            valid_sessions = set(self.calendar.sessions(start, expected))
                            if any(bar.session_date not in valid_sessions for bar in bars):
                                raise ValueError("Provider returned a nontrading-session bar")
                            incomplete = None
                            with self.sessions() as session:
                                summary = store.upsert_bars(
                                    session,
                                    security_id,
                                    bars,
                                    self.provider,
                                    now,
                                    receipt_id=receipt_ids.get(symbol),
                                )
                                cached = store.get_cached_bars(session, security_id, self.provider)
                                dates = {
                                    bar.date for bar in cached if bootstrap <= bar.date <= expected
                                }
                                missing = (
                                    (set(self.calendar.sessions(min(dates), expected)) - dates)
                                    if dates
                                    else {expected}
                                )
                                if missing:
                                    incomplete = (
                                        f"Incomplete coverage: {len(missing)} missing sessions"
                                    )
                                store.log_refresh(
                                    session,
                                    security_id,
                                    self.provider,
                                    "failed" if incomplete else "success",
                                    now,
                                    requested_start=start,
                                    requested_end=end,
                                    summary=summary,
                                    error=incomplete,
                                    stage=stage,
                                    receipt_id=receipt_ids.get(symbol),
                                )
                            if incomplete:
                                raise ValueError(incomplete)
                            result["synced"].append(
                                {
                                    "symbol": symbol,
                                    "stage": stage,
                                    "full_refresh": full_refresh,
                                    **asdict(summary),
                                }
                            )
                        except Exception as exc:
                            if symbol in receipt_ids:
                                from traderadar.data_quality.contracts import QualityIssue
                                from traderadar.data_quality.repository import record_issue
                                from traderadar.db.models import MarketDataReceipt

                                message = str(exc)
                                classification = (
                                    "incomplete_coverage"
                                    if "Incomplete coverage" in message
                                    else "non_session"
                                    if "nontrading-session" in message
                                    else "empty_response"
                                    if "no completed-session" in message
                                    else None
                                )
                                if classification:
                                    with self.sessions() as session:
                                        receipt_row = session.get(
                                            MarketDataReceipt, receipt_ids[symbol]
                                        )
                                        assert receipt_row is not None
                                        record_issue(
                                            session,
                                            receipt_row,
                                            QualityIssue(
                                                symbol=symbol,
                                                classification=classification,
                                                diagnostics={"stage": stage},
                                            ),
                                        )
                            failures.append((security_id, symbol, full_refresh))
                            if attempt + 1 == self.retry_attempts:
                                result["failed"][symbol] = str(exc)
                                with self.sessions() as session:
                                    store.log_refresh(
                                        session,
                                        security_id,
                                        self.provider,
                                        "failed",
                                        now,
                                        requested_start=start,
                                        requested_end=end,
                                        error=str(exc),
                                        stage=stage,
                                        receipt_id=receipt_ids.get(symbol),
                                    )
                    pending = failures
                    if not pending:
                        break
                    if attempt + 1 < self.retry_attempts:
                        self.sleep(self.backoff * 2**attempt)
        return result

    def _assess(
        self, security: Any, bars: list[Any], membership: Any, expected: date, now: datetime
    ) -> dict[str, Any]:
        required = self.calendar.sessions(expected - timedelta(days=180), expected)[-30:]
        by_date = {bar.date: bar for bar in bars if bar.date <= expected}
        recent = [by_date[day] for day in required if day in by_date]
        reasons: list[str] = []
        warnings: list[str] = []
        failures: list[str] = []
        if security.asset_type not in {"STOCK", "ETF"}:
            reasons.append("unknown_asset_type")
        if len(required) < 30 or len(recent) != 30:
            reasons.append("insufficient_history")
        latest = by_date.get(expected)
        if latest is not None and latest.close <= self.min_price:
            failures.append("price")
        average = sum(bar.volume for bar in recent) / 30 if len(recent) == 30 else None
        if average is not None and average <= self.min_average_volume:
            failures.append("volume")
        if security.asset_type == "ETF" and self.exclude_leveraged_inverse_etfs:
            if membership is not None and (membership.leveraged or membership.inverse):
                failures.append("leveraged_or_inverse_etf")
            elif membership is None or membership.leveraged is None or membership.inverse is None:
                warnings.append("unknown_etf_leverage_inverse")
        facts = {
            "version": "1",
            "expected_session": expected.isoformat(),
            "asset_type": security.asset_type,
            "listing_status": security.listing_status,
            "leveraged": membership.leveraged if membership else None,
            "inverse": membership.inverse if membership else None,
            "recent": [
                (day.isoformat(), by_date[day].close, by_date[day].volume)
                if day in by_date
                else (day.isoformat(), None, None)
                for day in required
            ],
            "rules": [
                self.min_price,
                self.min_average_volume,
                self.exclude_leveraged_inverse_etfs,
                30,
            ],
        }
        return {
            "version": "1",
            "fingerprint": hashlib.sha256(
                json.dumps(facts, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
            "status": "FAIL" if failures else "UNKNOWN" if reasons else "PASS",
            "reasons": failures + reasons,
            "warnings": warnings,
            "assessed_at": now.isoformat(),
            "expected_session": expected.isoformat(),
            "latest_close": latest.close if latest else None,
            "average_volume": average,
        }

    def sync(
        self,
        symbols: Iterable[str] | None = None,
        *,
        reconcile: bool = False,
        force_deep: bool = False,
    ) -> dict[str, Any]:
        selected = list(symbols) if symbols is not None else None
        if force_deep and not selected:
            raise ValueError("Forced deep sync requires explicit symbol selection")
        result = self._sync_stage(
            selected, stage="recent", window_days=self.recent_window_days, reconcile=reconcile
        )
        rows = self.cache_status(selected)["symbols"]
        extend = [
            row["symbol"]
            for row in rows
            if "insufficient_history" in row["basic_eligibility"]["reasons"]
            and row["symbol"] not in result["failed"]
            and any(item["symbol"] == row["symbol"] for item in result["synced"])
        ]
        if extend and self.recent_extension_days > self.recent_window_days:
            extension = self._sync_stage(
                extend, stage="recent", window_days=self.recent_extension_days
            )
            result["synced"].extend(extension["synced"])
            result["failed"].update(extension["failed"])
        rows = self.cache_status(selected)["symbols"]
        passing = [
            row["symbol"]
            for row in rows
            if (force_deep or row["basic_eligibility"]["status"] == "PASS")
            and (force_deep or row["symbol"] not in result["failed"])
        ]
        gate_evidence: dict[int, dict[str, Any]] = {}
        if self.option_gate is not None:
            candidates = [
                (row["security_id"], row["symbol"], row["basic_eligibility"].get("latest_close"))
                for row in rows
                if row["basic_eligibility"]["status"] == "PASS"
                and row["symbol"] not in result["failed"]
            ]
            gate_evidence = self.option_gate.refresh_many(candidates)
            blocked = [
                row
                for row in rows
                if row["symbol"] in passing
                and gate_evidence.get(row["security_id"], {}).get("status") != "PASS"
            ]
            result["option_gate"] = {
                "evidence": gate_evidence,
                "counts": dict(Counter(item["status"] for item in gate_evidence.values())),
                "bypassed": [row["symbol"] for row in blocked] if force_deep else [],
                "excluded": [row["symbol"] for row in blocked] if not force_deep else [],
                "force_deep_override": force_deep,
            }
            if not force_deep:
                passing = [
                    symbol for symbol in passing if symbol not in {r["symbol"] for r in blocked}
                ]
                result["skipped"].extend(row["symbol"] for row in blocked)
        if passing:
            deep = self._sync_stage(passing, stage="deep", reconcile=reconcile)
            result["synced"].extend(deep["synced"])
            for item in deep["synced"]:
                result["failed"].pop(item["symbol"], None)
            result["failed"].update(deep["failed"])
            result["skipped"].extend(deep["skipped"])
        rows = self.cache_status(selected)["symbols"]
        with self.sessions() as session:
            for row in rows:
                assessment = row["basic_eligibility"]
                store.save_eligibility_assessment(
                    session,
                    row["security_id"],
                    self.provider,
                    **{
                        key: assessment[key]
                        for key in (
                            "version",
                            "fingerprint",
                            "status",
                            "reasons",
                            "warnings",
                            "assessed_at",
                        )
                    },
                    expected_session=date.fromisoformat(assessment["expected_session"]),
                )
        synced = {item["symbol"] for item in result["synced"]}
        result["skipped"] = sorted(set(result["skipped"]) - synced - set(result["failed"]))
        return result

    def cache_status(self, symbols: Iterable[str] | None = None) -> dict[str, Any]:
        expected = self.calendar.latest_completed_session(self._now())
        rows: list[dict[str, Any]] = []
        with self.sessions() as session:
            for security in self._securities(session, symbols, allow_ambiguous=True):
                bars = store.get_cached_bars(session, security.id, self.provider)
                logs = self._logs(session, security.id)
                successes = [log for log in logs if log.state == "success"]
                dates = {bar.date for bar in bars if bar.date <= expected}
                latest = max(dates) if dates else None
                gaps = (
                    [
                        day.isoformat()
                        for day in self.calendar.sessions(min(dates), expected)
                        if day not in dates
                    ]
                    if dates
                    else []
                )
                membership = session.scalar(
                    select(UniverseMembership).where(
                        UniverseMembership.security_id == security.id,
                        UniverseMembership.active.is_(True),
                    )
                )
                basic = self._assess(security, bars, membership, expected, self._now())
                deep_logs = [log for log in logs if log.stage == "deep"]
                completed = [bar for bar in bars if bar.date <= expected]
                readiness = {
                    "status": "MISSING"
                    if not completed
                    else "STALE"
                    if latest != expected
                    else "INCOMPLETE"
                    if gaps or len(completed) < self.min_history_sessions
                    else "READY",
                    "completed_bar_count": len(completed),
                    "coverage_start": min(dates).isoformat() if dates else None,
                    "coverage_end": latest.isoformat() if latest else None,
                    "gaps": gaps,
                    "fresh": latest == expected,
                    "deep_request_attempted": bool(deep_logs),
                    "deep_request_successful": any(log.state == "success" for log in deep_logs),
                    "minimum_history_sessions": self.min_history_sessions,
                }
                rows.append(
                    {
                        "symbol": security.symbol,
                        "security_id": security.id,
                        "latest_session": latest.isoformat() if latest else None,
                        "missing": latest is None,
                        "stale": latest != expected or bool(gaps),
                        "gaps": gaps,
                        "coverage_start": min(dates).isoformat() if dates else None,
                        "last_success": successes[0].fetched_at if successes else None,
                        "last_error": logs[0].error if logs else None,
                        "earliest_revised_date": min(
                            (
                                log.earliest_revised_date
                                for log in logs
                                if log.earliest_revised_date is not None
                            ),
                            default=None,
                        ),
                        "basic_eligibility": basic,
                        "history_readiness": readiness,
                        "eligible": basic["status"] == "PASS",
                        "eligibility_reasons": basic["reasons"],
                    }
                )
        return {
            "expected_session": expected.isoformat(),
            "symbols": rows,
            "missing": sum(row["missing"] for row in rows),
            "stale": sum(row["stale"] for row in rows),
        }
