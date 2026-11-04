"""Append-only Yahoo observations, with causal offline policy evaluation."""

import hashlib
import json
import math
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from traderadar.db.models import DailyPrice
from traderadar.options.long_dated.contracts import LongDatedPolicy
from traderadar.options.long_dated.provider import LongDatedProvider, YahooLongDatedProvider
from traderadar.options.models import OptionEvidence

_KIND = "long_dated_eligibility"
_NY = ZoneInfo("America/New_York")


def _time(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return value.astimezone(_NY)


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (ValueError, TypeError):
        return None
    return result if math.isfinite(result) and result >= 0 else None


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


class LongDatedEligibilityService:
    def __init__(
        self,
        session_factory: Callable[[], AbstractContextManager[Session]],
        *,
        policy: LongDatedPolicy | None = None,
        provider: LongDatedProvider | None = None,
        artifact_root: Path | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self.session_factory = session_factory
        self.policy = policy or LongDatedPolicy()
        self.provider = provider
        self.artifact_root = Path(artifact_root) if artifact_root is not None else None
        self.clock = clock or (lambda: datetime.now(UTC))

    def _records(self, ids: Iterable[int], at: datetime) -> dict[int, dict[str, Any]]:
        references = [str(i) for i in ids]
        if not references:
            return {}
        with self.session_factory() as session:
            rows = session.scalars(
                select(OptionEvidence).where(
                    OptionEvidence.kind == _KIND, OptionEvidence.reference_id.in_(references)
                )
            )
            result: dict[int, dict[str, Any]] = {}
            for row in rows:
                payload = row.payload_json
                known = datetime.fromisoformat(payload["checked_at"])
                sid = int(row.reference_id or "0")
                if known <= at and (
                    sid not in result or known >= datetime.fromisoformat(result[sid]["checked_at"])
                ):
                    result[sid] = {**payload, "evidence_id": row.id}
            return result

    def statuses(
        self, security_ids: Iterable[int], *, asof: datetime | None = None
    ) -> dict[int, dict[str, Any]]:
        at = _time(asof or self.clock())
        ids = list(security_ids)
        records = self._records(ids, at)
        for sid, price in self._latest_prices(records, at).items():
            known = _time(datetime.fromisoformat(price["fetched_at"]))
            record = records[sid]
            if known > datetime.fromisoformat(record["checked_at"]):
                records[sid] = {**record, "spot": price["close"], "spot_price_id": price["id"]}
        return {sid: self._evaluate(records.get(sid), at) for sid in ids}

    def _latest_prices(self, ids: Iterable[int], at: datetime) -> dict[int, dict[str, Any]]:
        selected = list(ids)
        if not selected:
            return {}
        # Rank inside SQLite so a gate read never materializes full price histories.
        ranked = (
            select(
                DailyPrice.id,
                func.row_number()
                .over(
                    partition_by=DailyPrice.security_id,
                    order_by=(
                        DailyPrice.date.desc(),
                        func.julianday(DailyPrice.fetched_at).desc(),
                        DailyPrice.id.desc(),
                    ),
                )
                .label("rank"),
            )
            .where(
                DailyPrice.security_id.in_(selected),
                DailyPrice.date <= at.date(),
                func.julianday(DailyPrice.fetched_at) <= func.julianday(at.isoformat()),
            )
            .subquery()
        )
        with self.session_factory() as session:
            prices = session.scalars(
                select(DailyPrice)
                .join(ranked, ranked.c.id == DailyPrice.id)
                .where(ranked.c.rank == 1)
            )
            return {
                price.security_id: {
                    "id": price.id,
                    "close": price.close,
                    "fetched_at": price.fetched_at,
                }
                for price in prices
            }

    def status(self, security_id: int, *, asof: datetime | None = None) -> dict[str, Any]:
        return self.statuses([security_id], asof=asof)[security_id]

    def _evaluate(self, record: dict[str, Any] | None, at: datetime) -> dict[str, Any]:
        result: dict[str, Any] = {
            **(record or {}),
            "status": "UNKNOWN",
            "reasons": [],
            "warnings": [],
            "farthest_qualifying_expiry": None,
            "preferred_two_year": False,
            "qualifying_contract": None,
        }

        def finish(status: str, reason: str) -> dict[str, Any]:
            result.update(status=status, reasons=[reason])
            return result

        if record is None:
            return finish("UNKNOWN", "NO_CACHED_EVIDENCE")
        if record["policy_hash"] != self.policy.fingerprint:
            return finish("UNKNOWN", "POLICY_CHANGED")
        inventory_at = record.get("inventory_fetched_at")
        if inventory_at is None:
            return finish("UNKNOWN", "EXPIRATION_INVENTORY_UNAVAILABLE")
        if (at - datetime.fromisoformat(inventory_at)).total_seconds() >= (
            self.policy.inventory_ttl_seconds
        ):
            return finish("UNKNOWN", "STALE_EXPIRATION_INVENTORY")
        expiries = [date.fromisoformat(e) for e in record["observed_expirations"]]
        if not expiries or record.get("inventory_error"):
            return finish("UNKNOWN", "EXPIRATION_INVENTORY_UNAVAILABLE")
        candidates = sorted(
            [e.isoformat() for e in expiries if (e - at.date()).days > self.policy.min_days],
            reverse=True,
        )
        if not candidates:
            return finish("FAIL", "NO_OBSERVED_EXPIRY_BEYOND_MIN_DAYS")
        spot = _number(record.get("spot"))
        if not spot:
            return finish("UNKNOWN", "MISSING_UNDERLYING_PRICE")
        incomplete = False
        inspected: list[str] = []
        for expiry in candidates:
            chain = record["chains"].get(expiry)
            if chain is None:
                incomplete = True
                continue
            if (at - datetime.fromisoformat(chain["fetched_at"])).total_seconds() >= (
                self.policy.chain_ttl_seconds
            ):
                incomplete = True
                continue
            inspected.append(expiry)
            rows = chain.get("calls", [])
            if chain.get("error") or not rows or chain.get("truncated"):
                incomplete = True
            for row in rows:
                if not isinstance(row, dict):
                    incomplete = True
                    continue
                strike = _number(row.get("strike"))
                oi = _number(row.get("openInterest"))
                if strike is None or strike == 0:
                    incomplete = True
                    continue
                if (
                    not self.policy.min_strike_ratio
                    <= strike / spot
                    <= self.policy.max_strike_ratio
                ):
                    continue
                if oi is None or not oi.is_integer():
                    incomplete = True
                    continue
                if oi >= self.policy.min_open_interest:
                    try:
                        two_year = at.date().replace(year=at.year + 2)
                    except ValueError:
                        two_year = at.date().replace(year=at.year + 2, day=28)
                    preferred = date.fromisoformat(expiry) >= two_year
                    volume = _number(row.get("volume"))
                    result.update(
                        farthest_qualifying_expiry=expiry,
                        preferred_two_year=preferred,
                        qualifying_contract=row,
                        inspected_expirations=inspected,
                    )
                    result["warnings"] = ["UNDER_TWO_CALENDAR_YEARS"] if not preferred else []
                    if incomplete:
                        result["warnings"].append("INCOMPLETE_CHAIN_COVERAGE")
                    if volume is None:
                        result["warnings"].append("VOLUME_UNKNOWN")
                    elif volume == 0:
                        result["warnings"].append("ZERO_DAILY_VOLUME")
                    return finish("PASS", "OBSERVED_RELEVANT_CALL_WITH_SUFFICIENT_OI")
        result["inspected_expirations"] = inspected
        return finish(
            "UNKNOWN" if incomplete else "FAIL",
            "INCOMPLETE_LONG_DATED_COVERAGE"
            if incomplete
            else "NO_OBSERVED_CALL_WITH_SUFFICIENT_OI",
        )

    def refresh(
        self,
        security_id: int,
        symbol: str,
        *,
        spot: float | None = None,
        now: datetime | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        at = _time(now or self.clock())
        old = self._records([security_id], at).get(security_id)
        current = self.status(security_id, asof=at)
        if old and not force and old["policy_hash"] == self.policy.fingerprint:
            age = (at - datetime.fromisoformat(old["checked_at"])).total_seconds()
            if current["status"] == "UNKNOWN" and age < self.policy.unknown_retry_seconds:
                return current
            if current["status"] != "UNKNOWN" and (spot is None or spot == old.get("spot")):
                return current
        if self.provider is None:
            root = self.artifact_root or Path(".traderadar/options/eligibility")
            self.provider = YahooLongDatedProvider(root / "yfinance-cache")
        record: dict[str, Any] = {
            "security_id": security_id,
            "symbol": symbol,
            "spot": _number(spot),
            "checked_at": at.isoformat(),
            "fetched_at": at.isoformat(),
            "policy_hash": self.policy.fingerprint,
            "policy_version": self.policy.version,
            "observed_expirations": [],
            "inspected_expirations": [],
            "chains": {},
            "inventory_fetched_at": None,
            "source": "yfinance",
            "source_references": [],
        }
        if spot is None:
            record["spot"] = current.get("spot")
            if record["spot"] is None:
                price = self._latest_prices([security_id], at).get(security_id)
                if price is not None:
                    record["spot"] = _number(price["close"])
                    record["spot_price_id"] = price["id"]
        inventory_fresh = (
            old
            and old.get("inventory_fetched_at")
            and (at - datetime.fromisoformat(old["inventory_fetched_at"])).total_seconds()
            < self.policy.inventory_ttl_seconds
            and not old.get("inventory_error")
        )
        if inventory_fresh and not force and old is not None:
            record.update(
                observed_expirations=old["observed_expirations"],
                inventory_fetched_at=old["inventory_fetched_at"],
            )
        else:
            try:
                raw = self.provider.expirations(symbol)
                dates = sorted({date.fromisoformat(e).isoformat() for e in raw})
                fetched_at = _time(self.clock()) if now is None else at
                record.update(
                    observed_expirations=dates, inventory_fetched_at=fetched_at.isoformat()
                )
                if not dates:
                    record["inventory_error"] = "EMPTY_INVENTORY"
            except Exception as exc:
                record["inventory_error"] = type(exc).__name__
        candidates = sorted(
            [
                e
                for e in record["observed_expirations"]
                if (date.fromisoformat(e) - at.date()).days > self.policy.min_days
            ],
            reverse=True,
        )
        for expiry in candidates[: self.policy.max_expiries]:
            previous = old.get("chains", {}).get(expiry) if old else None
            if (
                previous
                and not force
                and not previous.get("error")
                and current["status"] != "UNKNOWN"
                and (at - datetime.fromisoformat(previous["fetched_at"])).total_seconds()
                < self.policy.chain_ttl_seconds
            ):
                chain = previous
            else:
                chain = {"fetched_at": at.isoformat(), "calls": []}
                try:
                    calls = self.provider.calls(symbol, expiry)
                    chain["calls"] = _clean(calls[:10000])
                    chain["truncated"] = len(calls) > 10000
                except Exception as exc:
                    chain["error"] = type(exc).__name__
                chain["fetched_at"] = (_time(self.clock()) if now is None else at).isoformat()
            record["chains"][expiry] = chain
            record["inspected_expirations"].append(expiry)
            if self._evaluate(record, at)["status"] == "PASS":
                break
        completed = _time(self.clock()) if now is None else at
        record["checked_at"] = completed.isoformat()
        record["fetched_at"] = completed.isoformat()
        identity = str(uuid4())
        record["source_references"] = [identity]
        if self.artifact_root is not None:
            self.artifact_root.mkdir(parents=True, exist_ok=True)
            raw_bytes = json.dumps(record, sort_keys=True, allow_nan=False).encode()
            digest = hashlib.sha256(raw_bytes).hexdigest()
            target = self.artifact_root / (digest + ".json")
            if not target.exists():
                target.write_bytes(raw_bytes)
            record["raw_artifact"] = str(target)
        with self.session_factory() as session:
            session.add(
                OptionEvidence(
                    id=identity, kind=_KIND, reference_id=str(security_id), payload_json=record
                )
            )
            session.commit()
        return self._evaluate({**record, "evidence_id": identity}, completed)

    def refresh_many(
        self,
        securities: list[tuple[int, str, float | None]],
        *,
        now: datetime | None = None,
        force: bool = False,
    ) -> dict[int, dict[str, Any]]:
        return {
            sid: self.refresh(sid, symbol, spot=spot, now=now, force=force)
            for sid, symbol, spot in securities
        }
