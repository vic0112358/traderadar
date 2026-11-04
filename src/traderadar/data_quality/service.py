"""Read-only evidence reports, offline replay and explicit bounded refetch."""

from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select

from traderadar.data_quality.contracts import QUALITY_VERSION, classify_row
from traderadar.data_quality.repository import record_receipt
from traderadar.data_quality.storage import ArtifactStore
from traderadar.db.models import MarketDataQualityEvent, MarketDataReceipt, RefreshLog


class DataQualityService:
    def __init__(
        self,
        session_factory: Any,
        artifacts: ArtifactStore,
        *,
        calendar: Any = None,
        provider: Any = None,
    ) -> None:
        self.sessions, self.artifacts = session_factory, artifacts
        self.calendar, self.provider = calendar, provider

    def quality_report(
        self, *, since: date | None = None, stage: str | None = None
    ) -> dict[str, Any]:
        with self.sessions() as session:
            receipts = list(session.scalars(select(MarketDataReceipt)))
            receipts = [
                r
                for r in receipts
                if (stage is None or r.stage == stage)
                and (since is None or datetime.fromisoformat(r.received_at).date() >= since)
            ]
            ids = {r.id for r in receipts}
            events = list(
                session.scalars(
                    select(MarketDataQualityEvent).where(MarketDataQualityEvent.receipt_id.in_(ids))
                )
            )
            logs = list(session.scalars(select(RefreshLog)))
            logs = [
                r
                for r in logs
                if (stage is None or r.stage == stage)
                and (since is None or datetime.fromisoformat(r.fetched_at).date() >= since)
            ]
            return {
                "quality_version": QUALITY_VERSION,
                "receipt_ids": sorted(ids),
                "attempts": len({r.attempt_id for r in receipts}),
                "symbol_attempts": len(receipts),
                "distinct_symbols": len({r.symbol_requested for r in receipts}),
                "failed_rows": len(
                    {(e.receipt_id, e.session_date) for e in events if e.session_date}
                ),
                "failed_symbol_attempts": len({e.receipt_id for e in events}),
                "classifications": dict(Counter(e.classification for e in events)),
                "refresh_attempts": len(logs),
                "legacy_attempts_without_receipt": sum(r.receipt_id is None for r in logs),
                "coverage": "observed_only",
                "reconstructed": True,
                "examples": [
                    {
                        "receipt_id": e.receipt_id,
                        "classification": e.classification,
                        "diagnostics": e.diagnostics_json,
                    }
                    for e in events[:20]
                ],
            }

    def inspect_receipt(self, receipt_id: int) -> dict[str, Any]:
        with self.sessions() as session:
            row = session.get(MarketDataReceipt, receipt_id)
            if row is None:
                raise ValueError("Unknown receipt")
            events = list(
                session.scalars(
                    select(MarketDataQualityEvent).where(
                        MarketDataQualityEvent.receipt_id == row.id
                    )
                )
            )
            return {
                "receipt_id": row.id,
                "provider": row.provider,
                "symbol": row.symbol_requested,
                "representation": row.representation,
                "received_at": row.received_at,
                "source_as_of": row.source_as_of,
                "content_sha256": row.content_sha256,
                "library_version": row.library_version,
                "parameters": row.parameters_json,
                "payload": self.artifacts.read(row.artifact_relative_path, row.content_sha256),
                "issues": [
                    {
                        "classification": e.classification,
                        "raw_row": e.raw_row_json,
                        "diagnostics": e.diagnostics_json,
                    }
                    for e in events
                ],
            }

    def replay_receipt(self, receipt_id: int) -> dict[str, Any]:
        inspected = self.inspect_receipt(receipt_id)
        cutoff = datetime.fromisoformat(inspected["received_at"])
        return {
            "receipt_id": receipt_id,
            "quality_version": QUALITY_VERSION,
            "network": False,
            "canonical_writes": False,
            "issues": [
                dict(raw_row=row, **issue)
                for row in inspected["payload"].get("rows", [])
                for issue in classify_row(row, calendar=self.calendar, cutoff=cutoff)
            ],
            "source_unavailable": inspected["payload"].get("source_unavailable")
            or inspected["payload"].get("absence_reason"),
        }

    def diagnose(self, *, symbol: str, session_date: date) -> dict[str, Any]:
        if self.provider is None:
            raise ValueError("A provider is required for explicit diagnosis")
        if not symbol.strip() or len(symbol) > 32:
            raise ValueError("Diagnosis requires one bounded symbol")
        batch = self.provider.fetch_daily_bars(
            [symbol], session_date, session_date + timedelta(days=1)
        )
        ids = []
        with self.sessions() as session:
            for receipt in batch.receipts:
                ids.append(record_receipt(session, receipt, self.artifacts, stage="diagnose").id)
        return {
            "symbol": symbol,
            "session": session_date.isoformat(),
            "receipt_ids": ids,
            "errors": batch.errors,
            "canonical_writes": False,
            "comparison": "same_provider_single_symbol",
            "adjustment_basis": "yahoo-split-adjusted-1",
        }

    def membership_as_of(self, security_id: int, cutoff: datetime) -> dict[str, Any]:
        from traderadar.db.models import UniverseMembershipEvent, serialize_timestamp

        serialize_timestamp(cutoff)
        with self.sessions() as session:
            events = list(
                session.scalars(
                    select(UniverseMembershipEvent).where(
                        UniverseMembershipEvent.security_id == security_id
                    )
                )
            )
            known = [e for e in events if datetime.fromisoformat(e.observed_at) <= cutoff]
            known.sort(key=lambda e: (datetime.fromisoformat(e.observed_at), e.id))
            latest: dict[str, Any] = {}
            for event in known:
                latest[event.source] = {
                    "active": event.active,
                    "attributes": event.observed_attributes or "UNKNOWN",
                    "observation_id": event.id,
                    "observed_at": event.observed_at,
                }
            return {
                "security_id": security_id,
                "sources": latest,
                "status": "OBSERVED" if known else "UNKNOWN",
                "coverage_start": min((e.observed_at for e in events), default=None),
                "knowledge_cutoff": cutoff.isoformat(),
            }
