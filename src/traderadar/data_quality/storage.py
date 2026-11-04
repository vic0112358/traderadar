"""Immutable content-addressed artifacts confined to a .traderadar tree."""

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any

from traderadar.data_quality.contracts import canonical


class ArtifactStore:
    def __init__(
        self, root: Path, *, max_bytes: int = 20_000_000, project_root: Path | None = None
    ) -> None:
        self.root = Path(root).resolve()
        project_root = Path(project_root or Path.cwd()).resolve()
        if not self.root.is_relative_to(project_root) or self.root == project_root:
            raise ValueError("Artifact root must be below the configured project root")
        self.max_bytes = max_bytes

    def path(self, relative: str) -> Path:
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root) or Path(relative).is_absolute():
            raise ValueError("Artifact path escapes configured root")
        return path

    def write(self, payload: dict[str, Any]) -> tuple[str, str]:
        data = canonical(payload)
        if len(data) > self.max_bytes:
            raise ValueError("Diagnostic artifact exceeds configured size limit")
        digest = hashlib.sha256(data).hexdigest()
        relative = f"{digest[:2]}/{digest}.json"
        target = self.path(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if target.read_bytes() != data:
                raise ValueError("Artifact checksum collision")
            return relative, digest
        fd, temporary = tempfile.mkstemp(dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return relative, digest

    def read(self, relative: str, digest: str) -> dict[str, Any]:
        import json

        data = self.path(relative).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Artifact checksum mismatch")
        result: dict[str, Any] = json.loads(data)
        return result
