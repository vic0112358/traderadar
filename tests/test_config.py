from pathlib import Path

import pytest

from traderadar.config import load_settings
from traderadar.errors import ConfigurationError


def test_defaults_are_project_local_and_read_only(tmp_path: Path) -> None:
    settings = load_settings(project_root=tmp_path, environ={})
    assert settings.data_dir == tmp_path / ".traderadar"
    assert settings.database_path == settings.data_dir / "traderadar.sqlite3"
    assert settings.timezone == "America/New_York"
    assert not list(tmp_path.iterdir())


def test_configuration_precedence(tmp_path: Path) -> None:
    config = tmp_path / "settings.yaml"
    config.write_text("data_dir: yaml-data\nbusy_timeout_ms: 1000\n")
    settings = load_settings(
        config,
        project_root=tmp_path,
        environ={"TRADERADAR_DATA_DIR": "env-data", "TRADERADAR_BUSY_TIMEOUT_MS": "2000"},
    )
    assert settings.data_dir == tmp_path / "env-data"
    assert settings.busy_timeout_ms == 2000
    settings = load_settings(
        config,
        project_root=tmp_path,
        data_dir=Path("cli-data"),
        database_path=Path("cli-data/custom.sqlite3"),
        environ={"TRADERADAR_DATA_DIR": "env-data"},
    )
    assert settings.data_dir == tmp_path / "cli-data"
    assert settings.database_path == tmp_path / "cli-data/custom.sqlite3"


def test_yaml_paths_resolve_relative_to_yaml_file(tmp_path: Path) -> None:
    folder = tmp_path / "configuration"
    folder.mkdir()
    config = folder / "settings.yaml"
    config.write_text("data_dir: storage\ndatabase_path: storage/custom.sqlite3\n")
    settings = load_settings(config, project_root=tmp_path, environ={})
    assert settings.data_dir == folder / "storage"
    assert settings.database_path == folder / "storage/custom.sqlite3"


@pytest.mark.parametrize(
    "yaml",
    [
        "[one, two]\n",
        "busy_timeout_ms: nope\n",
        "timezone: UTC\n",
        "unknown: value\n",
        "data_dir: [\n",
        "data_dir: [one, two]\n",
        "data_dir: null\n",
    ],
)
def test_invalid_yaml_is_rejected(tmp_path: Path, yaml: str) -> None:
    config = tmp_path / "settings.yaml"
    config.write_text(yaml)
    with pytest.raises(ConfigurationError):
        load_settings(config, project_root=tmp_path, environ={})


def test_invalid_config_encoding_is_a_configuration_error(tmp_path: Path) -> None:
    config = tmp_path / "settings.yaml"
    config.write_bytes(b"data_dir: \xff\n")
    with pytest.raises(ConfigurationError):
        load_settings(config, project_root=tmp_path, environ={})


@pytest.mark.parametrize("option", ["data_dir", "database_path"])
def test_storage_cannot_escape_project(tmp_path: Path, option: str) -> None:
    with pytest.raises(ConfigurationError):
        load_settings(project_root=tmp_path, environ={}, **{option: Path("../outside")})
    assert not (tmp_path.parent / "outside").exists()


def test_storage_cannot_escape_through_symlink(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ConfigurationError):
        load_settings(project_root=project, data_dir=Path("link/data"), environ={})
    assert not list(outside.iterdir())


def test_external_config_is_rejected_before_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    config = tmp_path / "external.yaml"
    config.write_text("data_dir: storage\n")
    original_read_text = Path.read_text

    def guarded_read_text(path: Path, *args: object, **kwargs: object) -> str:
        if path == config:
            pytest.fail("external configuration must not be read")
        return original_read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", guarded_read_text)
    with pytest.raises(ConfigurationError, match="config_path"):
        load_settings(config, project_root=project, environ={})
    assert not list(project.iterdir())


def test_recent_extension_cannot_shrink_window(tmp_path: Path) -> None:
    config = tmp_path / "bad.yaml"
    config.write_text("recent_window_days: 180\nrecent_extension_days: 90\n")
    with pytest.raises(ConfigurationError):
        load_settings(config, project_root=tmp_path, environ={})
