#!/usr/bin/env python3
"""Append today's "LEAPS Universe" Robinhood scan to robinhood_screens.tsv after the close,
then commit that file and push it to origin/main.

Run by the launchd agent com.traderadar.robinhood-screens. Usage:
  update_screens.py            normal run (skips holidays, before the close, or if already done)
  update_screens.py --dry-run  fetch and validate now, write, commit and push nothing
Claude CLI is used only to reach the Robinhood connector, and may call only two read-only
scan tools. Tickers come from the raw tool results, never from text written by the model.
"""

from __future__ import annotations

import fcntl
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars as xcals

HERE = Path(__file__).resolve().parent
TSV = HERE / "robinhood_screens.tsv"
STATE = Path.home() / "Library/Application Support/traderadar-robinhood-screens"
SCAN_ID = "af52be0a-47ad-4c10-af01-6781fe0d6bd0"
TITLE = "LEAPS Universe"
PREFIX = "mcp__claude_ai_Robinhood__"
ROW_CAP = 200  # Robinhood returns at most this many rows per call
COMMIT_PREFIX = "chore(robinhood): record screens for"
MAX_DRIFT = 5  # names that may enter/leave the live scan between calls

D30 = 'candlePeriod="1d", candleCount=30, session="all"'
# Saved scan definition (as run_scan reports it). A change in Robinhood stops the job,
# because the slices below would no longer match it.
SAVED = {
    ("type", "ANY_OF", ("ETF", "STOCK")),
    (f"volumeAvg({D30})", ">", ("500000",)),
    ("quote.bidPrice", ">", ("10.00",)),
    (f"optionsTotalVolumeAvg({D30})", ">", ("5000",)),
    ('optionsTotalOpenInterest(candlePeriod="1d", candleCount=1, session="all")', ">=", ("10000",)),
    ('type == "ETF" || fundamental.marketCap > 1000000000', "=", ("True",)),
    ('contains(optionsExpirationStyles, "Weeklys")', "=", ("True",)),
    ("atmIv720Day != atmIv270Day", "=", ("True",)),
    ("atmIv720Day <= 0.6", "=", ("True",)),
    (
        'tradeAllDay.price > 0.85 * closeEma(candlePeriod="1d", candleCount=200, session="all")',
        "=",
        ("True",),
    ),
}
BASE = [
    'type == "ETF" || type == "STOCK"',
    f"volumeAvg({D30}) > 500000",
    "quote.bidPrice > 10",
    f"optionsTotalVolumeAvg({D30}) > 5000",
    'optionsTotalOpenInterest(candlePeriod="1d", candleCount=1, session="all") >= 10000',
] + sorted(e for e, p, v in SAVED if v == ("True",))
SLICES = [
    "ivRank < 0.2",
    "ivRank >= 0.2 && ivRank < 0.4",
    "ivRank >= 0.4 && ivRank < 0.6",
    "ivRank >= 0.6 && ivRank < 0.8",
    "ivRank >= 0.8",
]


# Removed from the headless session entirely, on top of the two-tool allowlist.
DENY = [f"mcp__claude_ai_{s}" for s in ("Gmail", "Google_Drive", "Google_Calendar", "Claude_Docs")]
DENY += [
    PREFIX + t
    for t in """place_advanced_order place_crypto_order place_equity_order place_option_order
    cancel_advanced_order cancel_crypto_order cancel_equity_order cancel_option_order
    cancel_option_exercise exercise_option review_advanced_order review_equity_order
    review_option_order preview_crypto_order decline_trade_approval create_scan
    update_scan_config update_scan_filters create_alert update_alert delete_alert
    create_watchlist update_watchlist follow_watchlist unfollow_watchlist add_to_watchlist
    add_option_to_watchlist remove_from_watchlist remove_option_from_watchlist""".split()
]


class Failure(Exception):
    pass


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def find_claude() -> str:
    pattern = "~/.vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude"
    found = sorted(glob.glob(os.path.expanduser(pattern)), key=os.path.getmtime)
    path = shutil.which("claude") or (found[-1] if found else None)
    if not path:
        raise Failure("Claude CLI not found")
    return path


def preview_args(rank: str) -> dict:
    return {
        "filters": [
            {"expression": e, "predicate": "PREDICATE_EQUALS", "values": ["True"]}
            for e in [*BASE, rank]
        ],
        "columns": [{"display_name": "IV rank", "expression": "ivRank"}],
    }


def fetch() -> list[dict]:
    """Return the raw result object of every scan call."""
    calls = [f"run_scan: {json.dumps({'scan_id': SCAN_ID})}"]
    calls += [f"preview_scan: {json.dumps(preview_args(s))}" for s in SLICES]
    prompt = (
        "Call these Robinhood connector tools, once each, with exactly these JSON arguments, "
        "copied character for character. Load them with ToolSearch first if needed. Results may "
        "be saved to files; do not read them. Call nothing else, then reply DONE.\n\n"
        + "\n\n".join(calls)
    )
    tools = [PREFIX + "run_scan", PREFIX + "preview_scan"]
    cmd = [
        find_claude(),
        "-p",
        "--restricted",
        "--model",
        "sonnet",
        "--tools",
        "ToolSearch",
        "--allowedTools",
        ",".join(tools),
        "--disallowedTools",
        ",".join(DENY),
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-budget-usd",
        "3",
    ]
    # Clean environment: variables inherited from a Claude session stop connectors loading.
    env = {k: os.environ[k] for k in ("HOME", "USER", "TMPDIR") if k in os.environ}
    env |= {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "MCP_CONNECTION_NONBLOCKING": "false",
        "MAX_MCP_OUTPUT_TOKENS": "2000",  # large results go to files, not to the model
    }
    proc = subprocess.run(
        cmd, input=prompt, capture_output=True, text=True, timeout=600, cwd=STATE, env=env
    )
    (STATE / "last_stream.jsonl").write_text(proc.stdout)
    results, seen, problems = [], set(), []
    for line in proc.stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        content = (event.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_use":
                seen.add(block["name"])
            if block.get("type") != "tool_result":
                continue
            body = block.get("content")
            text = body if isinstance(body, str) else "".join(b.get("text", "") for b in body or [])
            saved = re.search(r"saved to:? (/.+?\.(?:txt|json))", text)
            if saved:
                text = Path(saved.group(1)).read_text()
            try:
                results.append(json.loads(text)["data"]["result"])
            except (ValueError, KeyError, TypeError):
                if block.get("is_error") or "rror" in text[:200]:
                    problems.append(text[:300])
    log(f"claude exit {proc.returncode}, tools used {sorted(seen)}, {len(results)} results")
    if not results:
        raise Failure(f"no scan results: {problems or proc.stderr[-300:] or proc.stdout[-300:]}")
    if problems:
        log(f"tool messages: {problems}")
    return results


def combine(results: list[dict]) -> list[str]:
    """Validate completeness and return tickers in scan order (IV rank ascending)."""
    main, slices = None, {}
    for r in results:
        filters = r["filters_applied"]
        if r.get("scan_id") == SCAN_ID:
            got = {(f["expression"], f["predicate"], tuple(f["values"])) for f in filters}
            if got != SAVED:
                raise Failure(f"saved scan was edited; update this script: {got ^ SAVED}")
            main = r
            continue
        exprs = {f["expression"] for f in filters}
        for s in SLICES:
            if exprs == {*BASE, s} and all(f["values"] == ["True"] for f in filters):
                slices[s] = r
    if main is None or len(slices) != len(SLICES):
        raise Failure(f"incomplete: saved scan={main is not None}, slices={sorted(slices)}")
    rank: dict[str, float] = {}
    for s, r in slices.items():
        rows = r["results"]
        if len(rows) != r["total_items"] or len(rows) > ROW_CAP:
            raise Failure(f"slice {s!r} truncated: {len(rows)} of {r['total_items']}")
        rank.update({x["ticker"]: float(x["columns"]["IV rank"]) for x in rows})
    first = [x["ticker"] for x in main["results"]]
    drift = [t for t in first if t not in rank]
    log(f"{len(rank)} tickers in slices, saved scan reports {main['total_items']}, drift {drift}")
    if not rank or len(drift) > MAX_DRIFT:
        raise Failure(f"slices disagree with the saved scan: {drift}")
    if main["total_items"] > ROW_CAP + 1 and abs(main["total_items"] - len(rank)) > MAX_DRIFT:
        raise Failure(f"expected {main['total_items']} tickers, got {len(rank)}")
    order = {t: i for i, t in enumerate(first)}
    return sorted(rank, key=lambda t: (rank[t], order.get(t, len(order))))


def write_row(day: str, tickers: list[str]) -> None:
    old = TSV.read_text()
    if not old.startswith("date\tscreen\ttickers\n") or not old.endswith("\n"):
        raise Failure("unexpected TSV layout, nothing written")
    key = f"{day}\t{TITLE}\t"
    kept = [x for x in old.splitlines(keepends=True) if not x.startswith(key)]
    new = "".join(kept) + key + ",".join(tickers) + "\n"
    shutil.copy2(TSV, TSV.with_name(TSV.name + ".bak"))
    fd, tmp = tempfile.mkstemp(dir=HERE, prefix=".screens-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(new)
        shutil.copymode(TSV, tmp)
        os.replace(tmp, TSV)
    except BaseException:
        os.unlink(tmp)
        raise


def git(*args: str) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"}
    proc = subprocess.run(
        ["git", "-C", str(HERE), *args], capture_output=True, text=True, timeout=120, env=env
    )
    if proc.returncode:
        raise Failure(f"git {args[0]}: {(proc.stderr or proc.stdout).strip()[-300:]}")
    return proc.stdout.strip()


def publish(day: str) -> None:
    """Commit the TSV alone and push it; refuse to push anyone's other local commits."""
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if branch != "main":
        raise Failure(f"row saved but not committed: repo is on {branch!r}, not main")
    if git("status", "--porcelain", "--", TSV.name):
        git("add", "--", TSV.name)
        git("commit", "--quiet", "-m", f"{COMMIT_PREFIX} {day}", "--only", "--", TSV.name)
        log(f"committed {git('rev-parse', '--short', 'HEAD')}")
    git("fetch", "--quiet", "origin", "main")
    pending = git("log", "--format=%s", "origin/main..HEAD").splitlines()
    if not pending:
        return
    other = [x for x in pending if not x.startswith(COMMIT_PREFIX)]
    if other:
        raise Failure(f"committed but not pushed: other unpushed commits on main: {other}")
    if git("rev-list", "--count", "HEAD..origin/main") != "0":
        raise Failure("committed but not pushed: origin/main has newer commits, pull first")
    git("push", "--quiet", "origin", "HEAD:refs/heads/main")
    log(f"pushed {len(pending)} commit(s) to origin/main")


def main() -> int:
    dry = "--dry-run" in sys.argv[1:]
    STATE.mkdir(parents=True, exist_ok=True)
    lock = open(STATE / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("another run is active")
        return 0
    now = datetime.now(ZoneInfo("America/New_York"))
    day = now.date().isoformat()
    done = STATE / "last_success"
    recorded = done.exists() and done.read_text().strip() == day
    if not dry:
        cal = xcals.get_calendar("XNYS")
        if not cal.is_session(day):
            log(f"{day} is not a trading day")
            return 0
        if now < cal.session_close(day):
            log("market has not closed yet")
            return 0
    try:
        if recorded and not dry:
            log(f"{day} already recorded")
            publish(day)  # retries an earlier failed commit or push
            return 0
        tickers = combine(fetch())
        if dry:
            TSV.read_text()
            with tempfile.TemporaryFile(dir=HERE):
                pass
            git("push", "--dry-run", "--quiet", "origin", "HEAD:refs/heads/main")
            log(f"dry run OK: {len(tickers)} tickers, {','.join(tickers[:8])}...")
            return 0
        write_row(day, tickers)
        done.write_text(day)
        log(f"wrote {day} with {len(tickers)} tickers")
        publish(day)
        return 0
    except Exception as exc:  # report every failure; a later run retries
        log(f"FAILED: {type(exc).__name__}: {exc}")
        subprocess.run(
            [
                "/usr/bin/osascript",
                "-e",
                'display notification "See update.log for details" '
                'with title "Robinhood screens update failed"',
            ],
            check=False,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
