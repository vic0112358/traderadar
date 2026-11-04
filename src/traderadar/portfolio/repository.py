"""Immutable, content-verified project-local snapshots, with retry-safe creation."""

import json
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from .contracts import digest


class PortfolioRepository:
    def __init__(self, root: Path):
        self.root = Path(root) / ".traderadar" / "portfolio"

    def write(self, kind: str, record: dict[str, Any]) -> str:
        if kind not in ("runs", "inputs", "allocations", "calibration"):
            raise ValueError("unknown portfolio record kind")
        rid = str(UUID(record["id"]))
        target = self.root / kind / f"{rid}.json"
        envelope = {"hash": digest(record), "record": record}
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("x") as handle:
                json.dump(envelope, handle, sort_keys=True, indent=2, allow_nan=False)
        except FileExistsError:
            if self.read(kind, rid) != record:
                raise ValueError("immutable portfolio record conflict") from None
        return rid

    def read(self, kind: str, rid: str) -> dict[str, Any]:
        if kind not in ("runs", "inputs", "allocations", "calibration"):
            raise ValueError("unknown portfolio record kind")
        target = self.root / kind / f"{UUID(rid)}.json"
        envelope = json.loads(target.read_text())
        if digest(envelope["record"]) != envelope["hash"]:
            raise ValueError("portfolio manifest hash mismatch")
        return cast(dict[str, Any], envelope["record"])
