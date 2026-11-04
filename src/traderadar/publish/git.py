"""Publish rendered scan results to a gh-pages worktree and push (never forced)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


class PublishError(RuntimeError):
    """Raised when a git step of publishing fails; carries git's stderr."""


def _run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], check=False, capture_output=True, text=True, cwd=cwd)


def _run_ok(args: list[str], cwd: Path) -> str:
    result = _run(args, cwd)
    if result.returncode != 0:
        raise PublishError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def _ref_exists(repo: Path, ref: str) -> bool:
    return _run(["show-ref", "--verify", "--quiet", ref], repo).returncode == 0


def ensure_worktree(repo: Path, worktree: Path, branch: str = "gh-pages") -> None:
    """Add a worktree for the branch, creating an orphan branch if it does not exist."""
    if worktree.exists() and (worktree / ".git").exists():
        return
    _run(["fetch", "origin", branch], repo)  # best effort; origin may lack the branch
    path = str(worktree)
    if _ref_exists(repo, f"refs/heads/{branch}"):
        _run_ok(["worktree", "add", path, branch], repo)
    elif _ref_exists(repo, f"refs/remotes/origin/{branch}"):
        _run_ok(["worktree", "add", "-b", branch, path, f"origin/{branch}"], repo)
    else:
        _run_ok(["worktree", "add", "--orphan", "-b", branch, path], repo)


def copy_day(build_day: Path, worktree: Path, day: str) -> None:
    """Replace worktree/days/<day>/ with the build and copy assets/ if absent."""
    target = worktree / "days" / day
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(build_day, target)
    assets = build_day / "assets"
    if assets.is_dir() and not (worktree / "assets").exists():
        shutil.copytree(assets, worktree / "assets")


def publish_commit_and_push(worktree: Path, day: str, push: bool) -> str | None:
    """Commit the day, root index and assets; push when asked. None if unchanged."""
    paths = [p for p in (f"days/{day}", "index.html", "assets") if (worktree / p).exists()]
    _run_ok(["add", "--", *paths], worktree)
    if _run(["diff", "--cached", "--quiet"], worktree).returncode == 0:
        return None
    _run_ok(["commit", "-m", f"publish: scan results for {day}"], worktree)
    sha = _run_ok(["rev-parse", "HEAD"], worktree)
    if push:
        result = _run(["push", "origin", "gh-pages"], worktree)
        if result.returncode != 0:
            raise PublishError(result.stderr.strip())
    return sha
