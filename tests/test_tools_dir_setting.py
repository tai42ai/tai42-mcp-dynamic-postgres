"""Unit tests for how ``TOOLS_DIR`` is read."""

import pytest

from tai42_mcp_dynamic_postgres.config.settings import postgres_settings


@pytest.mark.parametrize(
    ("value", "folder"),
    [
        (None, "{home}/.cache/tai42-mcp-dynamic-postgres/tools"),
        ("", "{home}/.cache/tai42-mcp-dynamic-postgres/tools"),
        ("~/tools", "{home}/tools"),
        ("/srv/~/my tools", "/srv/~/my tools"),
    ],
)
def test_an_empty_folder_is_the_default_one_and_a_leading_tilde_is_the_home(set_settings, tmp_path, value, folder):
    set_settings(HOME=str(tmp_path), TOOLS_DIR=value)
    assert postgres_settings().tools_dir == folder.format(home=tmp_path)
