"""Unit tests for where the settings are read from and for what a missing or wrong one says."""

import os

import pytest

from tai42_mcp_dynamic_postgres.config.settings import InvalidSettingsError, postgres_settings


def refused():
    """Read the settings, which must fail; return the variables the error names, sorted, and its text."""
    with pytest.raises(InvalidSettingsError) as caught:
        postgres_settings()
    message = str(caught.value)
    return sorted(line.split(":")[0].strip() for line in message.splitlines()[1:]), message


def test_the_env_file_of_the_start_folder_is_read(set_settings, tmp_path):
    (tmp_path / ".env").write_text("PG_DB=from_file\nPG_USER=from_file\nPASSWORD=other\nOTHER_PROGRAM=x\n")
    set_settings(PG_DB=None)
    before = dict(os.environ)
    settings = postgres_settings()
    assert settings.db == "from_file"
    # The environment wins over the file.
    assert settings.user == "test_user"
    assert settings.password.get_secret_value() == "test_password"
    # Nothing of the file reaches the process.
    assert dict(os.environ) == before


def test_the_other_names_of_the_env_file_are_ignored(set_settings, tmp_path):
    (tmp_path / ".env").write_text("HOST=other\nPORT=3000\nPOOL_TIMEOUT=1\nPG_POOL_MAX_SIZE=2\n")
    set_settings()
    settings = postgres_settings()
    assert (settings.host, settings.port) == ("localhost", 5432)
    assert (settings.pool_timeout, settings.pool_max_size) == (10, 2)


@pytest.mark.parametrize("quote", ["", "'", '"'])
def test_a_value_of_the_env_file_is_read_as_written(set_settings, tmp_path, quote):
    (tmp_path / ".env").write_text(f"PG_PASSWORD={quote}pa${{SS}}w${{PG_DB}}d{quote}\npg_host=from_file\nPG_PORT\n")
    set_settings(PG_PASSWORD=None, SS="zz")
    settings = postgres_settings()
    assert settings.password.get_secret_value() == "pa${SS}w${PG_DB}d"
    assert (settings.host, settings.port) == ("from_file", 5432)


def test_the_env_file_is_read_once(set_settings, tmp_path, caplog):
    (tmp_path / ".env").write_text("PG_DB=from_file\nPG_USER=from_file\nnot a setting\nPG_PASSWORD=from_file\n")
    set_settings(PG_DB=None, PG_USER=None, PG_PASSWORD=None)
    with caplog.at_level("WARNING", logger="dotenv"):
        settings = postgres_settings()
    # The parser warns of the line it cannot read each time it reads the file.
    assert len([message for message in caplog.messages if "could not parse statement" in message]) == 1
    assert (settings.db, settings.user, settings.password.get_secret_value()) == ("from_file",) * 3


def test_an_empty_variable_is_an_absent_one(set_settings, tmp_path):
    set_settings(PG_DB="", PG_USER="", PG_PASSWORD="", PG_HOST="", PG_PORT="")
    assert refused()[0] == ["PG_DB", "PG_PASSWORD", "PG_USER"]
    (tmp_path / ".env").write_text("PG_DB=from_file\nPG_USER=from_file\nPG_PASSWORD=from_file\nPG_POOL_TIMEOUT=\n")
    postgres_settings.cache_clear()
    settings = postgres_settings()
    assert (settings.db, settings.host, settings.port, settings.pool_timeout) == ("from_file", "localhost", 5432, 10)


def test_an_env_file_of_a_folder_above_is_not_read(set_settings, monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("PG_DB=above\n")
    start = tmp_path / "start"
    start.mkdir()
    monkeypatch.chdir(start)
    set_settings(PG_DB=None)
    with pytest.raises(InvalidSettingsError, match="PG_DB"):
        postgres_settings()


def test_an_invalid_setting_is_named_as_it_is_set_and_no_value_is_shown(set_settings):
    set_settings(PG_DB=None, PG_USER=None, PG_PORT="hunter2", PG_PASSWORD="hunter2")
    variables, message = refused()
    assert variables == ["PG_DB", "PG_PORT", "PG_USER"]
    assert "hunter2" not in message
