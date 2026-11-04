"""Repositories never update an existing observation."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.options.contracts import OptionContract, OptionQuote, Record
from traderadar.options.models import OptionContractRecord, OptionEvidence, OptionQuoteRecord


class OptionsRepository:
    def __init__(self, session: Session):
        self.session = session

    def append(self, kind: str, record: Record, reference_id: str | None = None) -> Record:
        old = self.session.get(OptionEvidence, record.id)
        payload = record.model_dump(mode="json")
        if old:
            if old.payload_json != payload:
                raise ValueError("immutable observation conflict")
            return record
        self.session.add(
            OptionEvidence(id=record.id, kind=kind, reference_id=reference_id, payload_json=payload)
        )
        self.session.flush()
        return record

    def records(self, kind: str, reference_id: str | None = None) -> list[dict[str, Any]]:
        stmt = select(OptionEvidence).where(OptionEvidence.kind == kind)
        if reference_id is not None:
            stmt = stmt.where(OptionEvidence.reference_id == reference_id)
        return [r.payload_json for r in self.session.scalars(stmt)]

    def contract(self, identity: str) -> OptionContract:
        row = self.session.get(OptionContractRecord, identity)
        if row is None:
            raise ValueError("unknown exact contract ID")
        return OptionContract.model_validate(row.payload_json)

    def quotes(self, contract_id: str) -> list[OptionQuote]:
        return sorted(
            [
                OptionQuote.model_validate(r.payload_json)
                for r in self.session.scalars(
                    select(OptionQuoteRecord).where(OptionQuoteRecord.contract_id == contract_id)
                )
            ],
            key=lambda q: (q.source_as_of, q.known_at, q.id),
        )
