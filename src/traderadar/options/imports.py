"""Bounded offline exchange importer. No broker execution or authentication."""

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from traderadar.options.contracts import (
    NY,
    EventObservation,
    OptionAnalytics,
    OptionContract,
    OptionQuote,
)
from traderadar.options.models import OptionContractRecord, OptionImportBatch, OptionQuoteRecord
from traderadar.options.repository import OptionsRepository


def checksum(records: list[dict[str, Any]]) -> str:
    return hashlib.sha256(
        json.dumps(records, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


class ImportEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: str
    batch_id: str
    request_id: str | None = None
    producer: str = Field(max_length=200)
    produced_at: datetime
    coverage_start: datetime
    coverage_end: datetime
    records: list[dict[str, Any]] = Field(max_length=10000)
    checksum: str

    @field_validator("produced_at", "coverage_start", "coverage_end")
    @classmethod
    def aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("aware timestamp required")
        return value.astimezone(NY)


def import_file(
    session: Session,
    path: Path,
    artifact_root: Path,
    *,
    allow_partial: bool = False,
    max_bytes: int = 10_000_000,
) -> dict[str, Any]:
    path = Path(path)
    artifact_root = Path(artifact_root)
    if path.stat().st_size > max_bytes:
        raise ValueError("IMPORT_SIZE_LIMIT")
    raw = path.read_bytes()
    artifact_root.mkdir(parents=True, exist_ok=True)
    raw_hash = hashlib.sha256(raw).hexdigest()
    try:
        env = ImportEnvelope.model_validate_json(raw)
        if env.schema_version != "1":
            raise ValueError("unsupported schema_version")
        if env.coverage_end < env.coverage_start:
            raise ValueError("invalid coverage interval")
        if checksum(env.records) != env.checksum:
            raise ValueError("CHECKSUM_MISMATCH")
        prior = session.get(OptionImportBatch, env.batch_id)
        if prior:
            if prior.payload_hash != raw_hash:
                raise ValueError("BATCH_HASH_CONFLICT")
            return dict(status="NO_OP", batch_id=env.batch_id, **prior.payload_json)
        accepted = []
        rejected = []
        for index, record in enumerate(env.records):
            try:
                if set(record) - {"contract", "quote", "analytics", "events"}:
                    raise ValueError("UNRECOGNIZED_RECORD_METADATA")
                contract = OptionContract.model_validate(record["contract"])
                quote = OptionQuote.model_validate(record["quote"])
                if quote.contract_id != contract.id or quote.batch_id != env.batch_id:
                    raise ValueError("IDENTITY_MISMATCH")
                if not env.coverage_start <= quote.source_as_of <= env.coverage_end:
                    raise ValueError("QUOTE_OUTSIDE_COVERAGE")
                if not contract.valid_from <= quote.source_as_of or (
                    contract.valid_to is not None and quote.source_as_of >= contract.valid_to
                ):
                    raise ValueError("CONTRACT_NOT_VALID_AT_QUOTE")
                old = session.get(OptionContractRecord, contract.id)
                if old and old.payload_json != contract.model_dump(mode="json"):
                    raise ValueError("CONTRACT_ID_CONFLICT")
                if session.get(OptionQuoteRecord, quote.id):
                    raise ValueError("QUOTE_ID_REUSED")
                analytics = [OptionAnalytics.model_validate(x) for x in record.get("analytics", [])]
                if any(a.quote_id != quote.id for a in analytics):
                    raise ValueError("ANALYTICS_QUOTE_ID")
                events = [EventObservation.model_validate(x) for x in record.get("events", [])]
                accepted.append((contract, quote, analytics, events))
            except (ValueError, KeyError, TypeError) as exc:
                rejected.append(dict(index=index, reason=str(exc)))
        if rejected and not allow_partial:
            raise ValueError("RECORD_REJECTIONS: " + json.dumps(rejected))
        ids = [q.id for _, q, _, _ in accepted]
        if len(ids) != len(set(ids)):
            raise ValueError("DUPLICATE_QUOTE_ID_IN_BATCH")
        contracts: dict[str, OptionContract] = {}
        for c, _, _, _ in accepted:
            if c.id in contracts and contracts[c.id] != c:
                raise ValueError("CONTRACT_ID_CONFLICT")
            contracts[c.id] = c
        manifest = dict(
            accepted=len(accepted),
            rejected=rejected,
            coverage_start=env.coverage_start.isoformat(),
            coverage_end=env.coverage_end.isoformat(),
            live_coverage=False,
            producer=env.producer,
            request_id=env.request_id,
            raw_hash=raw_hash,
        )
        # Validate everything before entering the atomic write savepoint.
        with session.begin_nested():
            session.add(
                OptionImportBatch(id=env.batch_id, payload_hash=raw_hash, payload_json=manifest)
            )
            session.flush()
            for c in contracts.values():
                if session.get(OptionContractRecord, c.id) is None:
                    session.add(
                        OptionContractRecord(
                            id=c.id,
                            security_id=c.security_id,
                            payload_json=c.model_dump(mode="json"),
                        )
                    )
            session.flush()
            repo = OptionsRepository(session)
            for _, q, analytics, events in accepted:
                session.add(
                    OptionQuoteRecord(
                        id=q.id,
                        contract_id=q.contract_id,
                        batch_id=q.batch_id,
                        known_at=q.known_at.isoformat(),
                        payload_json=q.model_dump(mode="json"),
                    )
                )
                for a in analytics:
                    repo.append("analytics", a, q.id)
                for e in events:
                    repo.append("event", e, str(e.security_id))
            session.flush()
        (artifact_root / (raw_hash + ".json")).write_bytes(raw)
        (artifact_root / (raw_hash + ".manifest.json")).write_text(json.dumps(manifest, indent=2))
        return dict(status="IMPORTED", batch_id=env.batch_id, **manifest)
    except Exception as exc:
        (artifact_root / (raw_hash + ".quarantine.json")).write_text(
            json.dumps(dict(raw_hash=raw_hash, reason=str(exc), status="QUARANTINED"))
        )
        raise
