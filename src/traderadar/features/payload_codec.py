"""Compressed JSON codec for stored snapshot payloads."""

from __future__ import annotations

import json
import zlib
from typing import Any


def encode_payload(payload: dict[str, Any] | None) -> bytes:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=True)
    return zlib.compress(text.encode(), level=6)


def decode_payload(blob: bytes) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(zlib.decompress(blob).decode())
    return payload
