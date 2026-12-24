"""The authored tai-plugin.yml validates as a contract-less mcp-server spec, both
copies stay in sync, and its mcp.env markers name every setting of the server and
the libpq variables the docs tell a user to set, each that has a default with that default.
"""

from __future__ import annotations

import os
import sys
import tomllib
from pathlib import Path

import pytest
import yaml
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from psycopg import pq
from tai42_contract.plugins import PluginItemKind, PluginSpec
from tai42_kit.plugins import validate_docs
from tai42_kit.utils.data.env_markers import parse_env_marker, scan_env_marker_refs

from tai42_mcp_dynamic_postgres.config.settings import PostgresSettings, postgres_settings

_REPO_ROOT = Path(__file__).resolve().parent.parent
_ROOT_SPEC = _REPO_ROOT / "tai-plugin.yml"
_PACKAGED_SPEC = _REPO_ROOT / "src" / "tai42_mcp_dynamic_postgres" / "tai-plugin.yml"

# Per-deployment values that must be supplied (bare `${VAR}` markers); every other
# marker carries the server's own default.
_REQUIRED_VARS = {"PG_DB", "PG_USER", "PG_PASSWORD"}

# Read by libpq in the server's process, not by the server's settings.
LIBPQ_VARIABLES = {"PGSSLMODE"}


def _spec() -> PluginSpec:
    return PluginSpec.model_validate(yaml.safe_load(_ROOT_SPEC.read_text(encoding="utf-8")))


def _pyproject() -> dict:
    return tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_spec_is_a_contract_less_mcp_server() -> None:
    spec = _spec()
    assert spec.ref == "tai42/mcp-dynamic-postgres"
    # An mcp-server package imports no tai42-contract, so it declares no range.
    assert spec.contract is None
    kinds = [item.kind for item in spec.provides]
    assert kinds == [PluginItemKind.MCP_SERVER]


def test_spec_version_matches_the_package_version() -> None:
    # The spec version equals the built wheel's version, so a listing always
    # resolves to the wheel that carries these docs.
    assert _spec().version == _pyproject()["project"]["version"]


def test_mcp_transport_launches_the_console_script() -> None:
    # The platform runs an mcp-server package from its own environment, which
    # exposes only the console scripts the package declares, so the command is
    # that script itself.
    mcp = _spec().provides[0].mcp
    assert mcp is not None
    console_scripts = _pyproject()["project"]["entry-points"]["console_scripts"]
    assert mcp.command in console_scripts
    assert mcp.command == "tai42-mcp-dynamic-postgres"
    assert mcp.args == []


def test_every_mcp_env_value_is_a_marker_of_its_own_variable() -> None:
    # A typo dropping the `!ENV ` prefix would hand a literal string to the
    # subprocess instead of resolving from the environment.
    mcp = _spec().provides[0].mcp
    assert mcp is not None
    markers = {name: parse_env_marker(value) for name, value in mcp.env.items()}
    assert [name for name, marker in markers.items() if marker is None or marker.var != name] == []


def test_every_setting_is_forwarded_and_a_default_is_the_servers_own(set_settings) -> None:
    # The process the platform starts gets only the variables named here.
    mcp = _spec().provides[0].mcp
    assert mcp is not None
    forwarded = {ref.var: ref.default for ref in scan_env_marker_refs(mcp.env)}
    fields = PostgresSettings.model_fields.items()
    settings_vars = {str(field.validation_alias or f"PG_{name.upper()}") for name, field in fields}
    assert forwarded.keys() == settings_vars | LIBPQ_VARIABLES
    assert {name for name, default in forwarded.items() if default is None} == _REQUIRED_VARS

    def read(**variables: str | None) -> dict:
        set_settings(**variables)
        settings = postgres_settings().model_dump()
        return settings | {"tools_dir": Path(settings["tools_dir"]).expanduser()}

    defaults = {name: default for name, default in forwarded.items() if default is not None}
    assert read(**defaults) == read(**dict.fromkeys(defaults))


def test_a_libpq_variable_is_forwarded_with_libpqs_own_default() -> None:
    mcp = _spec().provides[0].mcp
    assert mcp is not None
    forwarded = {ref.var: ref.default for ref in scan_env_marker_refs(mcp.env)}
    own = {option.envvar.decode(): option.compiled for option in pq.Conninfo.get_defaults() if option.envvar}
    for name in LIBPQ_VARIABLES:
        default = own[name]
        assert default is not None
        assert forwarded.get(name) == default.decode()


@pytest.mark.integration
@pytest.mark.usefixtures("db")
@pytest.mark.parametrize("sslmode", [None, "require"])
async def test_tls_demanded_of_the_launching_process_is_demanded_of_the_database(set_settings, tmp_path, sslmode):
    # The test's database offers no TLS.
    set_settings(PGSSLMODE=sslmode)
    mcp = _spec().provides[0].mcp
    assert mcp is not None
    env = {ref.var: os.environ.get(ref.var, ref.default or "N/A") for ref in scan_env_marker_refs(mcp.env)}
    log = tmp_path / "server.log"
    command = [sys.executable, "-m", "tai42_mcp_dynamic_postgres.cli.main"]
    server = Client(StdioTransport(command[0], command[1:], env=env, log_file=log))
    if sslmode is None:
        async with server:
            await server.ping()
        return
    with pytest.raises(Exception, match="closed"):
        async with server:
            await server.ping()
    assert "server does not support SSL, but SSL was required" in log.read_text()


def test_packaged_copy_is_identical_to_the_root_spec() -> None:
    assert _PACKAGED_SPEC.read_bytes() == _ROOT_SPEC.read_bytes()


def test_docs_and_spec_are_declared_in_package_data() -> None:
    package_data = _pyproject()["tool"]["setuptools"]["package-data"]["tai42_mcp_dynamic_postgres"]
    for pattern in ("tai-plugin.yml", "docs/*"):
        assert pattern in package_data, f"{pattern!r} must be shipped via package-data; got {package_data!r}"


def test_in_package_docs_satisfy_the_contract() -> None:
    docs_dir = _PACKAGED_SPEC.parent / "docs"
    files = {
        f"docs/{path.relative_to(docs_dir).as_posix()}": path.read_bytes()
        for path in docs_dir.rglob("*")
        if path.is_file()
    }
    # First-party plugin: full component subset allowed, but the shape, front
    # matter, and in-set references are still enforced.
    validate_docs(files, first_party=True)
