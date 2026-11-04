import json
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from traderadar.cli import app


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CliRunner:
    monkeypatch.chdir(tmp_path)
    for key in (
        "TRADERADAR_DATA_DIR",
        "TRADERADAR_DATABASE_PATH",
        "TRADERADAR_BUSY_TIMEOUT_MS",
    ):
        monkeypatch.delenv(key, raising=False)
    return CliRunner()


@pytest.mark.parametrize(
    "arguments",
    [
        ["--help"],
        ["--version"],
        ["db", "--help"],
        *[
            [group, "--help"]
            for group in (
                "reports",
                "research",
                "outcomes",
                "validation",
                "options",
                "paper",
                "portfolio",
            )
        ],
    ],
)
def test_information_commands_do_not_write(
    runner: CliRunner, tmp_path: Path, arguments: list[str]
) -> None:
    result = runner.invoke(app, arguments)
    assert result.exit_code == 0, result.output
    assert not list(tmp_path.iterdir())


def test_database_status_does_not_create_missing_database(
    runner: CliRunner, tmp_path: Path
) -> None:
    result = runner.invoke(app, ["--format", "json", "db", "status"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload
    assert not list(tmp_path.iterdir())


def test_init_twice_preserves_existing_configuration_and_data(
    runner: CliRunner, tmp_path: Path
) -> None:
    first = runner.invoke(app, ["init"])
    assert first.exit_code == 0, first.output
    directory = tmp_path / ".traderadar"
    config = directory / "config.yaml"
    database = directory / "traderadar.sqlite3"
    assert config.is_file()
    assert database.is_file()
    custom_config = config.read_bytes() + b"\n# retained user comment\n"
    config.write_bytes(custom_config)
    marker = directory / "keep.txt"
    marker.write_text("user data")
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE user_data (value TEXT)")
        connection.execute("INSERT INTO user_data VALUES ('keep')")
    second = runner.invoke(app, ["init"])
    assert second.exit_code == 0, second.output
    assert config.read_bytes() == custom_config
    assert marker.read_text() == "user data"
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT value FROM user_data").fetchone() == ("keep",)


def test_configuration_error_has_machine_readable_json(runner: CliRunner, tmp_path: Path) -> None:
    config = tmp_path / "bad.yaml"
    config.write_text("busy_timeout_ms: invalid\n")
    result = runner.invoke(app, ["--config", str(config), "--format", "json", "init"])
    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert payload.get("error")
    assert not (tmp_path / ".traderadar").exists()


def test_text_configuration_error_goes_to_stderr(runner: CliRunner, tmp_path: Path) -> None:
    config = tmp_path / "bad.yaml"
    config.write_text("data_dir: null\n")
    result = runner.invoke(app, ["--config", str(config), "init"])
    assert result.exit_code == 2
    assert result.stdout == ""
    assert result.stderr.strip()
    assert not (tmp_path / ".traderadar").exists()


def test_invalid_utf8_config_has_json_configuration_error(
    runner: CliRunner, tmp_path: Path
) -> None:
    config = tmp_path / "bad.yaml"
    config.write_bytes(b"data_dir: \xff\n")
    result = runner.invoke(app, ["--config", str(config), "--format", "json", "init"])
    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert payload["error_type"] == "ConfigurationError"
    assert payload["error"]
    assert not (tmp_path / ".traderadar").exists()


def test_database_failure_has_json_and_storage_exit_code(runner: CliRunner, tmp_path: Path) -> None:
    directory = tmp_path / ".traderadar"
    directory.mkdir()
    database = directory / "traderadar.sqlite3"
    database.write_bytes(b"not a SQLite database")
    result = runner.invoke(app, ["--format", "json", "db", "status"])
    assert result.exit_code == 1
    assert json.loads(result.stdout).get("error")
    assert database.read_bytes() == b"not a SQLite database"
