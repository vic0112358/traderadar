"""Immutable project-local observation exchange; never invokes a broker or producer."""

import hashlib
import json
import os
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from traderadar.db.models import Security, StrategyCandidate, StrategyObservation
from traderadar.options.contracts import NY, OptionContract, Record
from traderadar.options.imports import ImportEnvelope, checksum, import_file
from traderadar.options.models import OptionImportBatch
from traderadar.options.repository import OptionsRepository
from traderadar.watches.models import Watch

MAX_BYTES = 10_000_000


class ChainSlice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expiration: date
    right: Literal["CALL", "PUT"]
    complete: bool = False
    contract_ids: list[str] = Field(default_factory=list, max_length=10000)


class ChainCoverage(Record):
    security_id: int
    source_as_of: datetime
    known_at: datetime
    expirations: list[date] = Field(max_length=1000)
    enumeration_complete: bool = False
    slices: list[ChainSlice] = Field(default_factory=list, max_length=2000)
    request_id: str | None = None
    batch_id: str | None = None


class RequestedSecurity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    symbol: str
    exchange: str | None
    asset_type: str


class BridgeRequest(Record):
    observation_id: int | None = None
    watch_id: int | None = None
    security_ids: list[int]
    contract_ids: list[str]
    securities: list[RequestedSecurity]
    contracts: list[OptionContract]
    policy_version: str = "bridge-v1"
    policies: dict[str, str] = Field(
        default_factory=lambda: {
            "core": "farthest-viable-observed-ideally-two-calendar-years-v1",
            "coverage": "explicit-expiry-enumeration-and-chain-slices-v1",
        }
    )


class BridgeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1"]
    request_id: str
    envelope: ImportEnvelope
    coverage: list[ChainCoverage] = Field(default_factory=list, max_length=1000)


def _time(value: datetime | None) -> datetime:
    value = value or datetime.now(NY)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware timestamp required")
    return value.astimezone(NY)


def _root(root: Path) -> Path:
    root = Path(root).resolve()
    if not root.is_relative_to(Path.cwd().resolve()):
        raise ValueError("BRIDGE_PATH_OUTSIDE_PROJECT")
    return root


def _bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _immutable(path: Path, raw: bytes) -> None:
    if not path.resolve().is_relative_to(Path.cwd().resolve()):
        raise ValueError("BRIDGE_PATH_OUTSIDE_PROJECT")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError("IMMUTABLE_ARTIFACT_CONFLICT")
        return
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(name, path)
        except FileExistsError:
            if path.read_bytes() != raw:
                raise ValueError("IMMUTABLE_ARTIFACT_CONFLICT") from None
    finally:
        os.unlink(name)


def create_request(
    session: Session,
    root: Path,
    *,
    observation_id: int | None = None,
    watch_id: int | None = None,
    security_ids: list[int] | None = None,
    contract_ids: list[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    root = _root(root)
    at = _time(now)
    securities = set(security_ids or [])
    contracts = sorted(set(contract_ids or []))
    if watch_id is not None:
        watch = session.get(Watch, watch_id)
        if watch is None or watch.state not in {"WATCHING", "DEVELOPING", "TECHNICAL_CONFIRMED"}:
            raise ValueError("ACTIVE_WATCH_REQUIRED")
        try:
            discovered = _time(datetime.fromisoformat(watch.payload["discovered_at"]))
            expires = _time(datetime.fromisoformat(watch.payload["expires_at"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("WATCH_TIMING_UNAVAILABLE") from exc
        if not discovered <= at < expires:
            raise ValueError("WATCH_OUTSIDE_ACTIVE_INTERVAL")
        if observation_id is not None and observation_id != watch.original_observation_id:
            raise ValueError("FROZEN_OBSERVATION_MISMATCH")
        observation_id = watch.original_observation_id
    if observation_id is not None:
        obs = session.get(StrategyObservation, observation_id)
        if (
            obs is None
            or _time(datetime.fromisoformat(obs.observed_at)) > at
            or obs.signal_session > at.date()
        ):
            raise ValueError("OBSERVATION_UNAVAILABLE")
        if watch_id is not None and watch is not None and watch.candidate_id != obs.candidate_id:
            raise ValueError("WATCH_CANDIDATE_MISMATCH")
        candidate = session.get(StrategyCandidate, obs.candidate_id)
        if candidate is None:
            raise ValueError("CANDIDATE_UNAVAILABLE")
        if securities and securities != {candidate.security_id}:
            raise ValueError("OBSERVATION_SECURITY_MISMATCH")
        securities.add(candidate.security_id)
    repo = OptionsRepository(session)
    requested_contracts = []
    constrained_securities = set(securities)
    for identity in contracts:
        contract = repo.contract(identity)
        if constrained_securities and contract.security_id not in constrained_securities:
            raise ValueError("CONTRACT_SECURITY_MISMATCH")
        if (
            contract.created_at > at
            or not contract.valid_from <= at
            or (contract.valid_to and at >= contract.valid_to)
        ):
            raise ValueError("CONTRACT_UNAVAILABLE")
        securities.add(contract.security_id)
        requested_contracts.append(contract)
    if not securities or any(session.get(Security, identity) is None for identity in securities):
        raise ValueError("EXISTING_SECURITY_REQUIRED")
    requested_securities = []
    for security_id in sorted(securities):
        security = session.get(Security, security_id)
        assert security is not None
        requested_securities.append(
            RequestedSecurity(
                id=security.id,
                symbol=security.symbol,
                exchange=security.exchange,
                asset_type=security.asset_type,
            )
        )
    request = BridgeRequest(
        created_at=at,
        observation_id=observation_id,
        watch_id=watch_id,
        security_ids=sorted(securities),
        contract_ids=contracts,
        securities=requested_securities,
        contracts=requested_contracts,
    )
    payload = request.model_dump(mode="json", exclude={"id"})
    identity = hashlib.sha256(_bytes(payload)).hexdigest()
    result = dict(payload, id=identity)
    _immutable(root / "requests" / f"{identity}.json", _bytes(result))
    return result


def _past_fields(record: dict[str, Any], at: datetime) -> None:
    # Contract validity and scheduled future events are forward declarations, not observations.
    for key in (
        "created_at",
        "source_as_of",
        "fetched_at",
        "known_at",
        "retrieved_at",
        "published_at",
        "underlying_asof",
        "last_trade_asof",
    ):
        value = record.get(key)
        if value is not None and _time(datetime.fromisoformat(value)) > at:
            raise ValueError("FUTURE_OBSERVATION_TIMESTAMP")


def import_response(
    session: Session,
    root: Path,
    path: Path,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    root = _root(root)
    path = Path(path).resolve()
    if not path.is_relative_to(root):
        raise ValueError("RESPONSE_PATH_OUTSIDE_BRIDGE")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("BRIDGE_SIZE_LIMIT")
    raw = path.read_bytes()
    if len(raw) > MAX_BYTES:
        raise ValueError("BRIDGE_SIZE_LIMIT")
    at = _time(now)
    digest = hashlib.sha256(raw).hexdigest()
    _immutable(root / "responses" / f"{digest}.json", raw)
    try:
        return _import_response(session, root, raw, now=at)
    except Exception as exc:
        rejection_path = root / "rejections" / f"{digest}.json"
        if not rejection_path.exists():
            _immutable(
                rejection_path,
                _bytes(
                    {
                        "status": "REJECTED",
                        "response_hash": digest,
                        "received_at": at.isoformat(),
                        "reason": str(exc),
                    }
                ),
            )
        raise


def _import_response(
    session: Session,
    root: Path,
    raw: bytes,
    *,
    now: datetime,
) -> dict[str, Any]:
    digest = hashlib.sha256(raw).hexdigest()
    at = _time(now)
    response = BridgeResponse.model_validate_json(raw)
    if len(response.request_id) != 64 or any(
        c not in "0123456789abcdef" for c in response.request_id
    ):
        raise ValueError("INVALID_REQUEST_ID")
    request = BridgeRequest.model_validate_json(
        (root / "requests" / f"{response.request_id}.json").read_bytes()
    )
    expected_id = hashlib.sha256(
        _bytes(request.model_dump(mode="json", exclude={"id"}))
    ).hexdigest()
    if request.id != response.request_id or expected_id != request.id:
        raise ValueError("REQUEST_ARTIFACT_CONFLICT")
    env = response.envelope
    if env.schema_version != "1" or env.request_id != request.id:
        raise ValueError("REQUEST_CORRELATION_MISMATCH")
    if not request.created_at <= env.produced_at <= at:
        raise ValueError("PRODUCED_TIMESTAMP_ORDER")
    if not env.coverage_start <= env.coverage_end <= env.produced_at:
        raise ValueError("COVERAGE_TIMESTAMP_ORDER")
    if checksum(env.records) != env.checksum:
        raise ValueError("CHECKSUM_MISMATCH")
    contracts: dict[str, OptionContract] = {}
    for record in env.records:
        c = OptionContract.model_validate(record["contract"])
        if c.security_id not in request.security_ids:
            raise ValueError("SECURITY_OUTSIDE_REQUEST")
        if request.contract_ids and c.id not in request.contract_ids:
            raise ValueError("CONTRACT_OUTSIDE_REQUEST")
        contracts[c.id] = c
        for item in [
            record["contract"],
            record["quote"],
            *record.get("analytics", []),
            *record.get("events", []),
        ]:
            if "id" not in item or "created_at" not in item:
                raise ValueError("EXPLICIT_RECORD_ID_AND_CREATED_AT_REQUIRED")
            _past_fields(item, env.produced_at)
        for event in record.get("events", []):
            if event["security_id"] != c.security_id:
                raise ValueError("EVENT_SECURITY_MISMATCH")
    seen = set()
    for coverage in response.coverage:
        if coverage.security_id not in request.security_ids or coverage.security_id in seen:
            raise ValueError("COVERAGE_SECURITY_MISMATCH")
        seen.add(coverage.security_id)
        if not env.coverage_start <= coverage.source_as_of <= coverage.known_at <= env.produced_at:
            raise ValueError("COVERAGE_TIMESTAMP_ORDER")
        slice_keys = set()
        for part in coverage.slices:
            key = (part.expiration, part.right)
            if key in slice_keys or part.expiration not in coverage.expirations:
                raise ValueError("COVERAGE_SLICE_MISMATCH")
            slice_keys.add(key)
            if len(part.contract_ids) != len(set(part.contract_ids)):
                raise ValueError("DUPLICATE_COVERAGE_CONTRACT_ID")
            matching = {
                contract.id
                for contract in contracts.values()
                if (contract.security_id, contract.expiration, contract.right)
                == (coverage.security_id, part.expiration, part.right)
            }
            if part.complete and matching != set(part.contract_ids):
                raise ValueError("INCOMPLETE_COVERAGE_SLICE")
            for identity in part.contract_ids:
                covered_contract = contracts.get(identity)
                if covered_contract is None or (
                    covered_contract.security_id,
                    covered_contract.expiration,
                    covered_contract.right,
                ) != (coverage.security_id, part.expiration, part.right):
                    raise ValueError("COVERAGE_CONTRACT_MISMATCH")
        if coverage.enumeration_complete and any(
            c.expiration not in coverage.expirations
            for c in contracts.values()
            if c.security_id == coverage.security_id
        ):
            raise ValueError("EXPIRY_INVENTORY_MISMATCH")
    prior_path = root / "receipts" / f"{hashlib.sha256(env.batch_id.encode()).hexdigest()}.json"
    if prior_path.exists():
        prior = json.loads(prior_path.read_bytes())
        if prior["response_hash"] != digest:
            raise ValueError("RESPONSE_REPLAY_CONFLICT")
        if session.get(OptionImportBatch, env.batch_id) is not None:
            return dict(prior, status="NO_OP")
    _immutable(root / "responses" / f"{digest}.json", raw)
    envelope_path = root / "envelopes" / f"{digest}.json"
    _immutable(envelope_path, _bytes(env.model_dump(mode="json")))
    with session.begin_nested():
        result = import_file(session, envelope_path, root / "imports")
        repo = OptionsRepository(session)
        for index, coverage in enumerate(response.coverage):
            coverage = coverage.model_copy(
                update={
                    "id": f"bridge-{digest}-{index}",
                    "created_at": env.produced_at,
                    "request_id": request.id,
                    "batch_id": env.batch_id,
                    "payload_hash": digest,
                }
            )
            repo.append("chain_coverage", coverage, str(coverage.security_id))
        receipt = dict(
            result,
            response_hash=digest,
            received_at=at.isoformat(),
            coverage_count=len(response.coverage),
        )
        # Receipt time is the first accepted receipt, stable across DB rollback/retry.
        if prior_path.exists():
            receipt = json.loads(prior_path.read_bytes())
        _immutable(prior_path, _bytes(receipt))
    return receipt


def status(root: Path) -> dict[str, Any]:
    root = _root(root)
    return {
        "root": str(root),
        "schema_version": "1",
        "offline": True,
        "requests": len(list((root / "requests").glob("*.json"))),
        "responses": len(list((root / "responses").glob("*.json"))),
        "receipts": len(list((root / "receipts").glob("*.json"))),
        "rejections": len(list((root / "rejections").glob("*.json"))),
    }
