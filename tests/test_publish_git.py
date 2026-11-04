from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from traderadar.publish import git as pubgit
from traderadar.publish.git import (
    PublishError,
    copy_day,
    ensure_worktree,
    publish_commit_and_push,
)


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, Path]:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True)
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "t@example.com")
    _git(work, "config", "user.name", "Tester")
    (work / "README.md").write_text("x")
    _git(work, "add", "README.md")
    _git(work, "commit", "-m", "init")
    _git(work, "remote", "add", "origin", str(origin))
    return work, origin


def _build(tmp_path: Path, name: str, marker: str) -> Path:
    build = tmp_path / name
    (build / "assets").mkdir(parents=True, exist_ok=True)
    (build / "assets" / "lib.js").write_text("lib")
    (build / "index.html").write_text(marker)
    return build


def _publish(repo_dir: Path, tmp_path: Path, day: str, push: bool = True) -> str | None:
    wt = tmp_path / "wt"
    if not wt.exists():
        ensure_worktree(repo_dir, wt)
    copy_day(_build(tmp_path, f"build-{day}", day), wt, day)
    (wt / "index.html").write_text("root")
    return publish_commit_and_push(wt, day, push)


def test_first_publish_creates_orphan_gh_pages(repo, tmp_path):
    work, origin = repo
    sha = _publish(work, tmp_path, "2026-11-03")
    assert sha
    assert _git(origin, "rev-parse", "gh-pages") == sha
    assert _git(origin, "log", "-1", "--format=%s", "gh-pages") == (
        "publish: scan results for 2026-11-03"
    )
    assert _git(origin, "rev-list", "--count", "gh-pages") == "1"


def test_republish_same_day_keeps_other_days(repo, tmp_path):
    work, origin = repo
    _publish(work, tmp_path, "2026-11-02")
    _publish(work, tmp_path, "2026-11-03")
    wt = tmp_path / "wt"
    assert (wt / "days" / "2026-11-02" / "index.html").read_text() == "2026-11-02"
    assert (wt / "days" / "2026-11-03" / "index.html").exists()
    files = _git(origin, "ls-tree", "-r", "--name-only", "gh-pages").splitlines()
    assert "days/2026-11-02/index.html" in files
    assert "assets/lib.js" in files


def test_nothing_changed_returns_none(repo, tmp_path):
    work, _ = repo
    assert _publish(work, tmp_path, "2026-11-03")
    assert _publish(work, tmp_path, "2026-11-03") is None


def test_push_rejected_keeps_build_and_reports(repo, tmp_path):
    work, origin = repo
    hook = origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho nope >&2\nexit 1\n")
    hook.chmod(0o755)
    build = _build(tmp_path, "build-x", "x")
    wt = tmp_path / "wt"
    ensure_worktree(work, wt)
    copy_day(build, wt, "2026-11-03")
    with pytest.raises(PublishError, match="nope"):
        publish_commit_and_push(wt, "2026-11-03", True)
    assert build.exists()


def test_existing_remote_branch_is_checked_out(repo, tmp_path):
    work, origin = repo
    _publish(work, tmp_path, "2026-11-02")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", str(origin), str(clone)], check=True, capture_output=True)
    wt = tmp_path / "wt2"
    ensure_worktree(clone, wt)
    assert (wt / "days" / "2026-11-02" / "index.html").exists()


def test_no_force_flags_in_code():
    assert "--force" not in Path(pubgit.__file__).read_text()
