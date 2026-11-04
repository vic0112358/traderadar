"""Append-only content-addressed research sidecars and immutable run manifests."""

import json
from pathlib import Path
from typing import Any, cast

from .contracts import Snapshot, fingerprint


class ResearchRepository:
    def __init__(self, root: Path, *, project_root: Path | None = None):
        project = (project_root or Path(__file__).resolve().parents[3]).resolve()
        destination = Path(root).resolve()
        if not destination.is_relative_to(project):
            raise ValueError("Research artifacts must remain inside the project root")
        self.root = destination

    def _write(self, path: Path, payload: dict[str, Any]) -> Path:
        content = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x") as stream:
                stream.write(content)
        except FileExistsError:
            if path.read_text() != content:
                raise ValueError(f"Immutable research artifact conflict: {path}") from None
        return path

    def write_snapshot(self, snapshot: Snapshot) -> Path:
        payload = snapshot.model_dump(mode="json")
        digest = fingerprint(payload)
        return self._write(self.root / "snapshots" / snapshot.version / f"{digest}.json", payload)

    def write_manifest(self, run_id: str, payload: dict[str, Any]) -> Path:
        # IDs are data, never relative paths.
        if (
            not run_id
            or any(
                c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
                for c in run_id
            )
            or run_id in (".", "..")
        ):
            raise ValueError("Invalid run ID")
        return self._write(self.root / "runs" / f"{run_id}.json", {"run_id": run_id, **payload})

    def load_manifest(self, run_id: str) -> dict[str, Any]:
        if Path(run_id).name != run_id or run_id in (".", ".."):
            raise ValueError("Invalid run ID")
        return cast(dict[str, Any], json.loads((self.root / "runs" / f"{run_id}.json").read_text()))
