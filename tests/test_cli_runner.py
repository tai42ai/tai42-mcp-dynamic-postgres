"""Unit tests for the CLI runner and the app lifespan: transport selection,
stdio/host-port validation, and pool open/close around the server run. The tool
loader, connection pool, and FastMCP server are stubbed.
"""

import asyncio
import signal
import subprocess
import sys
from importlib.metadata import version

import pytest
from click.testing import CliRunner
from fastmcp import Client


@pytest.fixture
def runner_env(monkeypatch):
    import tai42_mcp_dynamic_postgres.cli.main as main_mod

    calls = {"load": None, "run_async": None, "closed": 0}

    async def fake_load(**kwargs):
        calls["load"] = kwargs

    class _FakeAcm:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *exc):
            return False

    def fake_get_async_connection():
        return _FakeAcm()

    async def fake_run_async(transport=None, **kwargs):
        calls["run_async"] = {"transport": transport, **kwargs}

    async def fake_close():
        calls["closed"] += 1

    monkeypatch.setattr(main_mod, "load_dynamic_tools", fake_load)
    monkeypatch.setattr(main_mod, "get_async_connection", fake_get_async_connection)
    monkeypatch.setattr(main_mod.mcp_app, "run_async", fake_run_async)
    monkeypatch.setattr(main_mod, "close_connection_pool", fake_close)
    return main_mod, calls


async def test_runner_stdio_starts_server_and_closes_pool(runner_env):
    main_mod, calls = runner_env
    result = await main_mod.runner(
        overwrite=True,
        readonly=False,
        allow_unfiltered=False,
        select_joined=(),
        ignore_insert_column=("id",),
        ignore_select_column=(),
        ignore_update_column=("id",),
        ignore_select_joined_column=(),
        transport="stdio",
        host="127.0.0.1",
        port=8000,
    )
    assert result is None
    assert calls["run_async"]["transport"] == "stdio"
    assert calls["closed"] == 1


async def test_runner_stdio_rejects_host_port(runner_env):
    main_mod, _ = runner_env
    with pytest.raises(Exception, match="stdio"):
        await main_mod.runner(
            overwrite=True,
            readonly=False,
            allow_unfiltered=False,
            select_joined=(),
            ignore_insert_column=(),
            ignore_select_column=(),
            ignore_update_column=(),
            ignore_select_joined_column=(),
            transport="stdio",
            host="0.0.0.0",
            port=9000,
        )


async def test_runner_http_passes_host_port(runner_env):
    main_mod, calls = runner_env
    await main_mod.runner(
        overwrite=True,
        readonly=True,
        allow_unfiltered=False,
        select_joined=(),
        ignore_insert_column=(),
        ignore_select_column=(),
        ignore_update_column=(),
        ignore_select_joined_column=(),
        transport="http",
        host="127.0.0.1",
        port=9001,
    )
    assert calls["run_async"]["transport"] == "http"
    assert calls["run_async"]["host"] == "127.0.0.1"
    assert calls["run_async"]["port"] == 9001


@pytest.mark.parametrize("step", ["load_dynamic_tools", "get_async_connection"])
def test_a_start_that_fails_closes_the_pool(runner_env, monkeypatch, caplog, step):
    main_mod, calls = runner_env

    def fail(**_options):
        raise ValueError("start failed")

    monkeypatch.setattr(main_mod, step, fail)
    result = CliRunner().invoke(main_mod.main, [])
    assert result.exit_code == 1
    assert "start failed" in caplog.text
    assert "The server did not start" in caplog.text
    assert "terminated" not in caplog.text
    assert calls["closed"] == 1
    assert calls["run_async"] is None


@pytest.mark.parametrize("server_fails", [False, True])
def test_a_pool_that_fails_to_close_fails_the_command(runner_env, monkeypatch, caplog, server_fails):
    main_mod, _ = runner_env

    async def failing_close():
        raise RuntimeError("close failed")

    async def failing_run(**_options):
        raise ValueError("server failed")

    monkeypatch.setattr(main_mod, "close_connection_pool", failing_close)
    if server_fails:
        monkeypatch.setattr(main_mod.mcp_app, "run_async", failing_run)
    result = CliRunner().invoke(main_mod.main, [])
    assert result.exit_code == 1
    assert str(result.exception) == "close failed"
    # The server's own error is still reported.
    assert ("server failed" in caplog.text) is server_fails
    assert ("Server terminated with an unexpected error" in caplog.text) is server_fails


@pytest.mark.usefixtures("interruptible")
@pytest.mark.parametrize("arguments", [[], ["-t", "http"]])
def test_an_interrupt_ends_with_its_code_and_closes_the_pool(runner_env, monkeypatch, arguments):
    main_mod, calls = runner_env

    async def interrupted_run(**_options):
        signal.raise_signal(signal.SIGINT)
        await asyncio.sleep(60)

    monkeypatch.setattr(main_mod.mcp_app, "run_async", interrupted_run)
    # The command ends the process on the spot; here that would end the tests.
    monkeypatch.setattr(main_mod.os, "_exit", sys.exit)
    result = CliRunner().invoke(main_mod.main, arguments)
    assert result.exit_code == 130
    assert "Aborted" not in result.output
    assert calls["closed"] == 1


async def test_a_cancelled_runner_cancels_the_stdio_server_and_does_not_wait_for_it(runner_env, monkeypatch):
    main_mod, calls = runner_env
    serving, cancelled, next_line = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def blocked_run(**_options):
        serving.set()
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.set()
            # As the read of stdin does, this holds the server until the client sends something.
            await next_line.wait()

    monkeypatch.setattr(main_mod.mcp_app, "run_async", blocked_run)
    options = main_mod.main.make_context("command", []).params
    running = asyncio.create_task(main_mod.runner(**options))
    await serving.wait()
    running.cancel()
    try:
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(running, 5)
        assert calls["closed"] == 1
        await asyncio.wait_for(cancelled.wait(), 5)
    finally:
        next_line.set()


# What the command line gives the loader where no option is set.
DEFAULTS = {
    "overwrite": True,
    "readonly": False,
    "allow_unfiltered": False,
    "ignore_insert_columns": [],
    "ignore_select_columns": [],
    "ignore_update_columns": ["id"],
    "ignore_select_joined_columns": [],
    "select_joined": [],
}


@pytest.mark.parametrize(
    ("arguments", "changed"),
    [
        ([], {}),
        (["--no-overwrite"], {"overwrite": False}),
        (["--readonly"], {"readonly": True}),
        (["--allow-unfiltered"], {"allow_unfiltered": True}),
        (["--ignore-insert-column", "a", "--ignore-insert-column", "b"], {"ignore_insert_columns": ["a", "b"]}),
        (["--ignore-select-column", "a"], {"ignore_select_columns": ["a"]}),
        (["--ignore-update-column", "a"], {"ignore_update_columns": ["a"]}),
        (["--ignore-select-joined-column", "a"], {"ignore_select_joined_columns": ["a"]}),
        (["--select-joined", "a,b", "--select-joined", "c,d"], {"select_joined": [["a", "b"], ["c", "d"]]}),
    ],
)
def test_each_option_reaches_the_loader_alone(runner_env, arguments, changed):
    main_mod, calls = runner_env
    assert CliRunner().invoke(main_mod.main, arguments).exit_code == 0
    assert calls["load"] == DEFAULTS | changed


def test_the_command_line_reaches_the_loader_and_the_server(runner_env):
    main_mod, calls = runner_env
    result = CliRunner().invoke(
        main_mod.main,
        [
            *("--no-overwrite", "--readonly", "--allow-unfiltered", "--select-joined", "a.b,a.c"),
            *("--ignore-insert-column", "i", "--ignore-select-column", "s", "--ignore-update-column", "u"),
            *("--ignore-select-joined-column", "j", "--transport", "sse", "--host", "127.0.0.2", "--port", "9001"),
        ],
    )
    assert result.exit_code == 0
    assert calls["load"] == {
        "overwrite": False,
        "readonly": True,
        "allow_unfiltered": True,
        "ignore_insert_columns": ["i"],
        "ignore_select_columns": ["s"],
        "ignore_update_columns": ["u"],
        "ignore_select_joined_columns": ["j"],
        "select_joined": [["a.b", "a.c"]],
    }
    assert calls["run_async"] == {"transport": "sse", "host": "127.0.0.2", "port": 9001}


async def test_the_server_gives_its_own_name_and_version(monkeypatch):
    import tai42_mcp_dynamic_postgres.core.app as app_mod

    async def no_pool():
        pass

    monkeypatch.setattr(app_mod, "get_connection_pool", no_pool)
    monkeypatch.setattr(app_mod, "close_connection_pool", no_pool)
    async with Client(app_mod.mcp_app) as client:
        served = client.initialize_result.serverInfo
    assert served.name == "tai42-mcp-dynamic-postgres"
    assert served.version == version("tai42-mcp-dynamic-postgres")


async def test_app_lifespan_opens_and_closes_pool(monkeypatch):
    import tai42_mcp_dynamic_postgres.core.app as app_mod

    events = []

    async def fake_get():
        events.append("open")

    async def fake_close():
        events.append("close")

    monkeypatch.setattr(app_mod, "get_connection_pool", fake_get)
    monkeypatch.setattr(app_mod, "close_connection_pool", fake_close)

    async with app_mod.lifespan(app_mod.mcp_app):
        assert events == ["open"]
    assert events == ["open", "close"]


def run_command(*arguments):
    """Run the command in a process of its own, where nothing of the package is imported yet."""
    command = [sys.executable, "-m", "tai42_mcp_dynamic_postgres.cli.main", *arguments]
    return subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)


def test_help_needs_no_setting(set_settings):
    set_settings(PG_DB=None, PG_USER=None, PG_PASSWORD=None)
    result = run_command("--help")
    assert result.returncode == 0
    assert "--readonly" in result.stdout
    assert result.stderr == ""


def test_a_missing_setting_is_said_without_a_traceback_or_a_value(set_settings):
    set_settings(PG_DB=None, PG_PASSWORD="hunter2")
    result = run_command()
    assert result.returncode == 1
    assert "PG_DB: Field required" in result.stderr
    assert "Traceback" not in result.stderr
    assert "hunter2" not in result.stderr + result.stdout
