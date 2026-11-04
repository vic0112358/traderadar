"""Offline, CLI-friendly orchestration over explicitly imported JSON evidence."""

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from traderadar.strategies.contracts import CandidateAssessment

from .allocation import allocate
from .contracts import (
    AllocationResult,
    ExactContract,
    HoldingsSnapshot,
    PositionInputSnapshot,
    Record,
    ReturnSample,
    SectorSnapshot,
    SelectionPolicy,
    SelectionRun,
    digest,
)
from .repository import PortfolioRepository
from .selection import assess_cohort


class CohortInput(Record):
    asof: datetime
    policy: SelectionPolicy
    candidates: tuple[CandidateAssessment, ...]
    returns: tuple[ReturnSample, ...] = ()
    holdings: tuple[HoldingsSnapshot, ...] = ()
    sectors: tuple[SectorSnapshot, ...] = ()
    positions: PositionInputSnapshot | None = None
    contracts: tuple[ExactContract, ...] = ()
    shared_report_id: str | None = None
    source_ids: tuple[str, ...] = ()


def import_manifest(path: str | Path) -> CohortInput:
    return CohortInput.model_validate(json.loads(Path(path).read_text()))


class PortfolioService:
    def __init__(self, root: str | Path) -> None:
        self.repository = PortfolioRepository(Path(root))

    def assess(self, payload: CohortInput | dict[str, Any]) -> SelectionRun:
        data = payload if isinstance(payload, CohortInput) else CohortInput.model_validate(payload)
        run = assess_cohort(
            list(data.candidates),
            asof=data.asof,
            policy=data.policy,
            returns=data.returns,
            holdings=data.holdings,
            sectors=data.sectors,
            positions=data.positions,
            shared_report_id=data.shared_report_id,
            full_input_revision=digest(data),
        )
        self.repository.write("inputs", {"id": run.id, "cohort": data.model_dump(mode="json")})
        self.repository.write("runs", run.model_dump(mode="json"))
        return run

    def explain(self, run_id: str) -> SelectionRun:
        return SelectionRun.model_validate(self.repository.read("runs", run_id))

    def allocate(self, run_id: str, budget: Decimal | str, currency: str) -> AllocationResult:
        run = self.explain(run_id)
        data = CohortInput.model_validate(self.repository.read("inputs", run_id)["cohort"])
        result = allocate(
            run, data.contracts, budget=budget, currency=currency, positions=data.positions
        )
        # One immutable proposal per selection. A new quote/budget needs a new run.
        self.repository.write(
            "allocations", {"id": run.id, "proposal": result.model_dump(mode="json")}
        )
        return result
