from __future__ import annotations

import json
import math

from traderadar.features.payload_codec import decode_payload, encode_payload


def _same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a):
            return math.isnan(b)
        return a == b
    if isinstance(a, dict):
        return (
            isinstance(b, dict)
            and a.keys() == b.keys()
            and all(_same(a[k], b[k]) for k in a)
        )
    if isinstance(a, list):
        return (
            isinstance(b, list)
            and len(a) == len(b)
            and all(_same(x, y) for x, y in zip(a, b))
        )
    return type(a) is type(b) and a == b


def test_round_trip_special_values():
    d = {
        "none": None,
        "t": True,
        "f": False,
        "x": 1.5,
        "nan": float("nan"),
        "inf": float("inf"),
        "ninf": float("-inf"),
        "date": "2026-11-03",
        "nested": {"a": [1, None, float("nan"), {"b": [True, "z"]}], "c": {}},
        "empty": [],
    }
    out = decode_payload(encode_payload(d))
    assert math.isnan(out["nan"])
    assert out["inf"] == float("inf")
    assert _same(d, out)


def test_compresses_snapshot_like_payload():
    entry = {
        "value": 1.0,
        "status": "READY",
        "reasons": [],
        "warnings": [],
        "required_bars": 1,
        "available_bars": 9,
        "seed_updates": None,
        "seed_weight": None,
        "mature": None,
    }
    d = {f"indicator_{i}": dict(entry, value=float(i)) for i in range(300)}
    raw = len(json.dumps(d).encode())
    enc = len(encode_payload(d))
    print(f"compression ratio: {raw / enc:.2f} ({raw} -> {enc})")
    assert enc * 5 <= raw


def test_encoding_is_deterministic():
    a = {"a": 1, "b": {"x": 1, "y": 2}}
    b = {"b": {"y": 2, "x": 1}, "a": 1}
    assert encode_payload(a) == encode_payload(b)
