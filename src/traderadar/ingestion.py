"""Injected, transactional orchestration of the broad daily-price cache."""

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
        min_history_sessions: int = 30,
        exclude_leveraged_inverse_etfs: bool = True,
    ) -> None:
        if (
            min(bootstrap_years, batch_size, overlap_days, retry_attempts, reconciliation_days) < 1
            or min(retry_backoff_seconds, refresh_ttl_seconds) < 0
        ):
            raise ValueError("Ingestion limits must be positive; backoff/TTL cannot be negative")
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

    def sync(
        self, symbols: Iterable[str] | None = None, *, reconcile: bool = False
    ) -> dict[str, Any]:
        now = self._now()
        expected = self.calendar.latest_completed_session(now)
        try:
            bootstrap = expected.replace(year=expected.year - self.bootstrap_years)
        except ValueError:  # Leap day.
            bootstrap = expected.replace(year=expected.year - self.bootstrap_years, day=28)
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
                    if bar.date <= expected
                }
                gaps = (
                    set(self.calendar.sessions(min(cached_dates), expected)) - cached_dates
                    if cached_dates
                    else set()
                )
                logs = self._logs(session, security.id)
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
                                    session, security_id, bars, self.provider, now
                                )
                                cached = store.get_cached_bars(session, security_id, self.provider)
                                dates = {bar.date for bar in cached if bar.date <= expected}
                                missing = set(self.calendar.sessions(min(dates), expected)) - dates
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
                                )
                            if incomplete:
                                raise ValueError(incomplete)
                            result["synced"].append(
                                {"symbol": symbol, "full_refresh": full_refresh, **asdict(summary)}
                            )
                        except Exception as exc:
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
                                    )
                    pending = failures
                    if not pending:
                        break
                    if attempt + 1 < self.retry_attempts:
                        self.sleep(self.backoff * 2**attempt)
        return result

    def cache_status(self, symbols: Iterable[str] | None = None) -> dict[str, Any]:
        expected = self.calendar.latest_completed_session(self._now())
        rows: list[dict[str, Any]] = []
        with self.sessions() as session:
            for security in self._securities(session, symbols, allow_ambiguous=True):
                bars = store.get_cached_bars(session, security.id, self.provider)
                logs = self._logs(session, security.id)
                successes = [log for log in logs if log.state == "success"]
                dates = {bar.date for bar in bars}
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
                recent = sorted(bars, key=lambda bar: bar.date)[-30:]
                membership = session.scalar(
                    select(UniverseMembership).where(
                        UniverseMembership.security_id == security.id,
                        UniverseMembership.active.is_(True),
                    )
                )
                reasons = []
                if len(bars) < self.min_history_sessions or len(recent) < 30:
                    reasons.append("insufficient_history")
                if recent and recent[-1].close <= self.min_price:
                    reasons.append("price")
                if (
                    len(recent) == 30
                    and sum(bar.volume for bar in recent) / 30 <= self.min_average_volume
                ):
                    reasons.append("volume")
                if latest != expected or gaps:
                    reasons.append("stale_or_gapped_history")
                if security.asset_type == "UNKNOWN":
                    reasons.append("unknown_asset_type")
                if security.asset_type == "ETF" and self.exclude_leveraged_inverse_etfs:
                    if (
                        membership is None
                        or membership.leveraged is None
                        or membership.inverse is None
                    ):
                        reasons.append("unknown_etf_leverage_inverse")
                    elif membership.leveraged or membership.inverse:
                        reasons.append("leveraged_or_inverse_etf")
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
                        "eligible": not reasons,
                        "eligibility_reasons": reasons,
                    }
                )
        return {
            "expected_session": expected.isoformat(),
            "symbols": rows,
            "missing": sum(row["missing"] for row in rows),
            "stale": sum(row["stale"] for row in rows),
        }
