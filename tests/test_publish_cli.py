import json
import subprocess
from pathlib import Path

import pytest
from test_publish_model import candidate, manifest, report
from typer.testing import CliRunner

from traderadar.cli import app


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


@pytest.fixture
def repo_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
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
    monkeypatch.chdir(work)
    return work, origin


def test_unknown_scan_fails_before_writing(repo_cwd: tuple[Path, Path], tmp_path: Path) -> None:
    runner = CliRunner()
    assert runner.invoke(app, ["init"]).exit_code == 0
    build = tmp_path / "build"
    result = runner.invoke(
        app, ["--format", "json", "publish", "--scan-id", "nope", "--build-dir", str(build)]
    )
    assert result.exit_code == 1, result.output
    assert "error" in json.loads(result.stdout)
    assert not build.exists()
    assert _git(repo_cwd[0], "worktree", "list").count("\n") == 0


def test_no_push_builds_locally_only(
    repo_cwd: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, origin = repo_cwd
    runner = CliRunner()
    assert runner.invoke(app, ["init"]).exit_code == 0
    monkeypatch.setattr(
        "traderadar.publish.service.load_scan",
        lambda data_dir, scan_id: (manifest(), report({"CORE": [candidate(1, "AAA")]})),
    )
    build = tmp_path / "build"
    result = runner.invoke(
        app,
        [
            "--format",
            "json",
            "publish",
            "--scan-id",
            "scan-1",
            "--build-dir",
            str(build),
            "--no-push",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["day"] == "2026-10-15"
    assert payload["rows"] == 1
    assert (build / "index.html").exists()
    assert _git(origin, "branch", "--list").strip() == ""
    assert _git(work, "branch", "--list", "gh-pages") == ""
    assert _git(work, "worktree", "list").count("\n") == 0


def test_dirty_worktree_is_refused(
    repo_cwd: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = CliRunner()
    assert runner.invoke(app, ["init"]).exit_code == 0
    monkeypatch.setattr(
        "traderadar.publish.service.load_scan",
        lambda data_dir, scan_id: (manifest(), report({})),
    )
    args = [
        "--format",
        "json",
        "publish",
        "--scan-id",
        "scan-1",
        "--build-dir",
        str(tmp_path / "b"),
    ]
    assert runner.invoke(app, args).exit_code == 0
    worktree = next(Path.cwd().glob("**/gh-pages-worktree"))
    (worktree / "stray.txt").write_text("dirty")
    result = runner.invoke(app, args)
    assert result.exit_code == 1
    assert "uncommitted" in json.loads(result.stdout)["error"]
    assert not (worktree / "days" / "2026-10-15" / "stray.txt").exists()


def test_no_push_adds_no_commit_to_gh_pages(
    repo_cwd: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, origin = repo_cwd
    runner = CliRunner()
    assert runner.invoke(app, ["init"]).exit_code == 0
    monkeypatch.setattr(
        "traderadar.publish.service.load_scan",
        lambda data_dir, scan_id: (manifest(), report({})),
    )
    base = [
        "--format",
        "json",
        "publish",
        "--scan-id",
        "scan-1",
        "--build-dir",
        str(tmp_path / "b"),
    ]
    assert runner.invoke(app, base).exit_code == 0
    before = _git(work, "rev-parse", "gh-pages")
    assert runner.invoke(app, [*base, "--no-push"]).exit_code == 0
    assert _git(work, "rev-parse", "gh-pages") == before
    assert _git(origin, "rev-parse", "gh-pages") == before


def test_outside_git_repository_is_configuration_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    result = CliRunner().invoke(app, ["--format", "json", "publish", "--scan-id", "x"])
    assert result.exit_code == 2
    assert "git repository" in json.loads(result.stdout)["error"]


def test_cli_help_lists_publish_options() -> None:
    result = CliRunner().invoke(app, ["publish", "--help"])
    assert result.exit_code == 0
    for option in ("--scan-id", "--build-dir", "--no-push", "--label"):
        assert option in result.output


def test_two_labels_same_day_keep_both_folders(
    repo_cwd: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work, origin = repo_cwd
    runner = CliRunner()
    assert runner.invoke(app, ["init"]).exit_code == 0
    monkeypatch.setattr(
        "traderadar.publish.service.load_scan",
        lambda data_dir, scan_id: (manifest(), report({"CORE": [candidate(1, "AAA")]})),
    )

    def publish(label: str):
        return runner.invoke(
            app,
            ["--format", "json", "publish", "--scan-id", "scan-1", "--build-dir",
             str(tmp_path / "b"), "--label", label],
        )  # fmt: skip

    short, full = publish("Shortlist"), publish("../x")
    assert short.exit_code == 0 and full.exit_code == 0, (short.output, full.output)
    assert json.loads(short.stdout)["day"] == "2026-10-15-shortlist"
    assert json.loads(full.stdout)["day"] == "2026-10-15-x"
    tree = _git(origin, "ls-tree", "-r", "--name-only", "gh-pages")
    assert "days/2026-10-15-shortlist/index.html" in tree
    assert "days/2026-10-15-x/index.html" in tree
    root = _git(origin, "show", "gh-pages:index.html")
    assert "days/2026-10-15-shortlist/index.html" in root
    assert "days/2026-10-15-x/index.html" in root
    assert (tmp_path / "b" / "2026-10-15-x" / "index.html").exists()


def test_label_without_alphanumerics_is_refused(
    repo_cwd: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = CliRunner()
    assert runner.invoke(app, ["init"]).exit_code == 0
    monkeypatch.setattr(
        "traderadar.publish.service.load_scan",
        lambda data_dir, scan_id: (manifest(), report({})),
    )
    result = runner.invoke(
        app, ["--format", "json", "publish", "--scan-id", "s", "--no-push", "--label", "///"]
    )
    assert result.exit_code == 1
