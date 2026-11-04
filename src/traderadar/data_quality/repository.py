"""Transaction-neutral, idempotent receipt and issue persistence."""

import hashlib
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.data_quality.contracts import ProviderReceipt, QualityIssue, canonical
from traderadar.data_quality.storage import ArtifactStore
from traderadar.db.models import MarketDataQualityEvent, MarketDataReceipt


def record_issue(session: Session, receipt: MarketDataReceipt, issue: QualityIssue) -> None:
    fingerprint = hashlib.sha256(canonical(issue.model_dump(mode="json"))).hexdigest()
    existing = session.scalar(
        select(MarketDataQualityEvent).where(
            MarketDataQualityEvent.receipt_id == receipt.id,
            MarketDataQualityEvent.event_fingerprint == fingerprint,
        )
    )
    if existing is None:
        session.add(
            MarketDataQualityEvent(
                receipt_id=receipt.id,
                security_id=receipt.security_id,
                session_date=issue.session_date,
                rule_version=issue.rule_version,
                classification=issue.classification,
                severity=issue.severity,
                raw_row_json=issue.raw_row,
                diagnostics_json=issue.diagnostics,
                observed_at=receipt.received_at,
                event_fingerprint=fingerprint,
            )
        )


def record_receipt(
    session: Session,
    receipt: ProviderReceipt,
    artifacts: ArtifactStore,
    *,
    security_id: int | None = None,
    stage: str = "diagnose",
) -> MarketDataReceipt:
    relative, digest = artifacts.write(receipt.payload)
    row = session.scalar(
        select(MarketDataReceipt).where(
            MarketDataReceipt.attempt_id == receipt.attempt_id,
            MarketDataReceipt.symbol_requested == receipt.symbol_requested,
            MarketDataReceipt.content_sha256 == digest,
            MarketDataReceipt.representation == receipt.representation,
        )
    )
    if row is None:
        values: dict[str, Any] = receipt.model_dump(exclude={"payload", "issues", "parameters"})
        row = MarketDataReceipt(
            **values,
            security_id=security_id,
            stage=stage,
            artifact_relative_path=relative,
            content_sha256=digest,
            request_fingerprint=hashlib.sha256(canonical(receipt.parameters)).hexdigest(),
            parameters_json=receipt.parameters,
        )
        session.add(row)
        session.flush()
    for issue in receipt.issues:
        record_issue(session, row, issue)
    session.flush()
    return row
