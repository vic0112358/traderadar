"""Offline, evidence-preserving provisional contract review rankings."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from traderadar.options.contracts import NY, OptionAnalytics, OptionContract
from traderadar.options.liquidity import assess_liquidity
from traderadar.options.models import OptionContractRecord
from traderadar.options.repository import OptionsRepository

VERSION = "provisional-selection-v1"
MAX_CONTRACTS = 5000
MAX_PAIRS = 10000


def _anniversary(day: date) -> date:
    try:
        return day.replace(year=day.year + 2)
    except ValueError:
        return day.replace(year=day.year + 2, day=28)


def _inventory(
    session: Session, security_id: int, asof: datetime, right: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if asof.tzinfo is None or asof.utcoffset() is None:
        raise ValueError("aware asof required")
    asof = asof.astimezone(NY)
    repo = OptionsRepository(session)
    rows = list(
        session.scalars(
            select(OptionContractRecord)
            .where(OptionContractRecord.security_id == security_id)
            .order_by(OptionContractRecord.id)
            .limit(MAX_CONTRACTS + 1)
        )
    )
    if len(rows) > MAX_CONTRACTS:
        raise ValueError("contract enumeration exceeds bounded selection limit")
    result: list[dict[str, Any]] = []
    expirations = set()
    for row in rows:
        c = OptionContract.model_validate(row.payload_json)
        if c.right != right or c.created_at > asof or c.valid_from > asof:
            continue
        expirations.add(c.expiration.isoformat())
        reasons = []
        if c.valid_to is not None and asof >= c.valid_to:
            reasons.append("CONTRACT_NOT_VALID")
        if c.expiration <= asof.date():
            reasons.append("EXPIRED")
        if (
            not c.standard_deliverable
            or c.exercise_style != "AMERICAN"
            or c.settlement != "PHYSICAL"
        ):
            reasons.append("UNSUPPORTED_CONTRACT")
        quotes = [
            q
            for q in repo.quotes(c.id)
            if q.source_as_of <= asof
            and q.known_at <= asof
            and q.created_at <= asof
            and q.source_as_of >= c.valid_from
            and (c.valid_to is None or q.source_as_of < c.valid_to)
        ]
        q = quotes[-1] if quotes else None
        a = None
        if q is None:
            reasons.append("QUOTE_UNKNOWN")
        else:
            reasons.extend(assess_liquidity(q, asof, quantity=1).reasons)
            analytics = [OptionAnalytics.model_validate(x) for x in repo.records("analytics", q.id)]
            analytics = [
                x
                for x in analytics
                if x.quote_id == q.id
                and q.known_at <= x.created_at <= asof
                and x.theta_unit == "currency/share/calendar-day"
                and x.vega_unit == "currency/share/volatility-percentage-point"
                and x.day_count == "ACT/365"
            ]
            if analytics:
                a = max(analytics, key=lambda x: (x.created_at, x.id))
        delta = a.delta if a else None
        if (
            delta is None
            or not (-1 <= delta <= 1)
            or (right == "CALL" and delta <= 0)
            or (right == "PUT" and delta >= 0)
        ):
            reasons.append("DELTA_UNKNOWN_OR_INVALID")
            delta = None
        result.append(dict(contract=c, quote=q, analytics=a, delta=delta, reasons=reasons))
    evidence = []
    for x in repo.records("chain_coverage", str(security_id)):
        if x.get("security_id") != security_id:
            continue
        try:
            source = datetime.fromisoformat(x["source_as_of"])
            known = datetime.fromisoformat(x["known_at"])
            created = datetime.fromisoformat(x["created_at"])
            if source <= known <= asof and created <= asof:
                evidence.append(x)
        except (KeyError, TypeError, ValueError):
            continue
    latest = (
        max(evidence, key=lambda x: (datetime.fromisoformat(x["known_at"]), x["id"]))
        if evidence
        else None
    )
    coverage = dict(
        status="PARTIAL_OBSERVED",
        enumeration_complete=False,
        observed_expirations=sorted(expirations),
        evidence_id=None,
        source_max_age_seconds=60,
        chain_slices_complete=False,
        diagnostics=[],
        warning="Farthest observed viable expiration only; global inventory unverified",
    )
    if latest:
        age = (asof - datetime.fromisoformat(latest["source_as_of"])).total_seconds()
        fresh = age <= 60
        complete = bool(latest["enumeration_complete"]) and fresh
        inventory = latest["expirations"]
        slices = latest["slices"]
        slices_complete = complete and all(
            any(
                part["expiration"] == expiry and part["right"] == right and part["complete"]
                for part in slices
            )
            for expiry in set(inventory) | expirations
        )
        diagnostics = []
        if not fresh:
            diagnostics.append("STALE_CHAIN_COVERAGE")
        if not slices_complete:
            diagnostics.append("INCOMPLETE_CHAIN_SLICES")
        coverage.update(
            evidence_id=latest["id"],
            enumeration_complete=complete,
            reported_enumeration_complete=latest["enumeration_complete"],
            source_age_seconds=age,
            enumerated_expirations=inventory,
            slices=slices,
            chain_slices_complete=slices_complete,
            diagnostics=diagnostics,
        )
        if complete:
            coverage["status"] = "ENUMERATED"
    return result, coverage


def _score(item: dict[str, Any], maturity: bool, delta_preferred: bool) -> dict[str, Any]:
    q = item["quote"]
    components: dict[str, dict[str, Any]] = {
        "liquidity": {
            "value": 30 if q is not None and not assess_liquidity(q, q.known_at).reasons else 0,
            "maximum": 30,
        },
        "delta_preference": {
            "value": (25 if delta_preferred else 10) if item["delta"] is not None else None,
            "maximum": 25,
        },
        "maturity_preference": {"value": 20 if maturity else 0, "maximum": 20},
        "open_interest": {
            "value": min(10, q.open_interest / 100)
            if q is not None
            and q.open_interest is not None
            and q.open_interest_asof is not None
            and q.open_interest_asof <= q.source_as_of.date()
            else None,
            "maximum": 10,
        },
        "event_and_iv_history": {"value": None, "maximum": 15},
    }
    return dict(
        score=sum(x["value"] or 0 for x in components.values()),
        maximum=100,
        coverage=sum(x["maximum"] for x in components.values() if x["value"] is not None) / 100,
        components=components,
        missing_inputs=[k for k, v in components.items() if v["value"] is None],
    )


def _public(item: dict[str, Any]) -> dict[str, Any]:
    c, q, a = item["contract"], item["quote"], item["analytics"]
    return dict(
        contract_id=c.id,
        contract=c.model_dump(mode="json"),
        quote_id=q.id if q else None,
        quote=q.model_dump(mode="json") if q else None,
        analytics_id=a.id if a else None,
        analytics=a.model_dump(mode="json") if a else None,
        delta=item["delta"],
        expiration=c.expiration.isoformat(),
        reason_codes=item["reasons"],
        status="REVIEW_ONLY",
    )


def rank_long_calls(
    session: Session, security_id: int, asof: datetime, *, profile: str = "CORE"
) -> dict[str, Any]:
    """Rank viable observed calls; maturity is primary for CORE, never ENTRY_READY."""
    if profile not in {"CORE", "TACTICAL"}:
        raise ValueError("profile must be CORE or TACTICAL")
    items, coverage = _inventory(session, security_id, asof, "CALL")
    anniversary = _anniversary(asof.astimezone(NY).date())
    ranked: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for item in items:
        c = item["contract"]
        preferred = item["delta"] is not None and 0.60 <= item["delta"] <= 0.75
        row = _public(item) | _score(
            item,
            c.expiration >= anniversary
            if profile == "CORE"
            else 30 <= (c.expiration - asof.date()).days <= 180,
            preferred,
        )
        row["two_year_preferred"] = c.expiration >= anniversary
        (rejected if item["reasons"] else ranked).append(row)
    ranked.sort(
        key=lambda x: (
            ((-date.fromisoformat(x["expiration"]).toordinal(),) if profile == "CORE" else ())
            + (-x["coverage"], -x["score"], x["contract_id"])
        )
    )
    return dict(
        policy="long-call-" + profile.lower(),
        policy_version=VERSION,
        profile=profile,
        preferences=dict(
            delta=[0.60, 0.75],
            delta_band_is_hard_gate=False,
            maturity="FARTHEST_VIABLE_OBSERVED" if profile == "CORE" else "30_TO_180_DAYS",
            two_calendar_years_preferred=profile == "CORE",
        ),
        reason_codes=["LESS_THAN_TWO_YEARS"]
        if profile == "CORE" and not any(x["two_year_preferred"] for x in ranked)
        else [],
        score_name="Option Quality Score",
        provisional=True,
        ranked=ranked,
        rejected=rejected,
        coverage=coverage,
        two_year_anniversary=anniversary.isoformat(),
        two_year_viable=any(x["two_year_preferred"] for x in ranked),
        selected_observed_expiration=ranked[0]["expiration"] if ranked else None,
    )


def rank_pcs(session: Session, security_id: int, asof: datetime) -> dict[str, Any]:
    """Rank synchronous defined-risk put credits with explicit zero-fee assumption."""
    items, coverage = _inventory(session, security_id, asof, "PUT")
    ranked: list[dict[str, Any]] = []
    rejected = [_public(x) for x in items if x["reasons"]]
    viable = [x for x in items if not x["reasons"]]
    groups: dict[date, list[dict[str, Any]]] = {}
    for item in viable:
        groups.setdefault(item["contract"].expiration, []).append(item)
    for group in groups.values():
        group.sort(key=lambda item: (item["contract"].strike, item["contract"].id))
    pairs = 0
    for short in viable:
        for long in groups[short["contract"].expiration]:
            s, lc = short["contract"], long["contract"]
            if s.strike <= lc.strike:
                break
            pairs += 1
            if pairs > MAX_PAIRS:
                raise ValueError("spread enumeration exceeds bounded selection limit")
            reasons = []
            if any(
                getattr(s, k) != getattr(lc, k)
                for k in ("currency", "multiplier", "deliverable_id", "adjustment_version")
            ):
                reasons.append("UNMATCHED_TERMS")
            sq, lq = short["quote"], long["quote"]
            if abs((sq.source_as_of - lq.source_as_of).total_seconds()) > 30:
                reasons.append("ASYNCHRONOUS_LEGS")
            credit, width = sq.bid - lq.ask, s.strike - lc.strike
            if not Decimal(0) < credit < width:
                reasons.append("INVALID_CONSERVATIVE_CREDIT")
            preferred = 0.15 <= abs(short["delta"]) <= 0.30
            dte = (s.expiration - asof.astimezone(NY).date()).days
            score = _score(short, 30 <= dte <= 60, preferred)
            long_oi = _score(long, 30 <= dte <= 60, preferred)["components"]["open_interest"]
            short_oi = score["components"]["open_interest"]
            if long_oi["value"] is None or short_oi["value"] is None:
                if short_oi["value"] is not None:
                    score["score"] -= short_oi["value"]
                    score["coverage"] -= 0.10
                    score["missing_inputs"].append("open_interest")
                short_oi["value"] = None
            else:
                score["score"] -= short_oi["value"]
                short_oi["value"] = min(short_oi["value"], long_oi["value"])
                score["score"] += short_oi["value"]
            row = dict(
                short_contract_id=s.id,
                long_contract_id=lc.id,
                expiration=s.expiration.isoformat(),
                legs=[_public(short), _public(long)],
                quote_ids=[sq.id, lq.id],
                quantity=1,
                reason_codes=reasons,
                status="REVIEW_ONLY",
                credit=str(credit),
                width=str(width),
                fees="0",
                fee_assumption="ZERO_FEES_ASSUMED_NOT_OBSERVED",
                max_profit=str(credit * s.multiplier),
                max_loss=str((width - credit) * s.multiplier),
                breakeven=str(s.strike - credit),
                dte=dte,
                **score,
            )
            (rejected if reasons else ranked).append(row)
    ranked.sort(
        key=lambda x: (
            -x["coverage"],
            -x["score"],
            x["expiration"],
            x["short_contract_id"],
            x["long_contract_id"],
        )
    )
    return dict(
        policy="pcs",
        policy_version=VERSION,
        score_name="PCS Quality Score",
        provisional=True,
        preferences=dict(dte=[30, 60], absolute_short_delta=[0.15, 0.30]),
        ranked=ranked,
        rejected=rejected,
        coverage=coverage,
        pair_limit=MAX_PAIRS,
    )
