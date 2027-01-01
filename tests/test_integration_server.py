"""End-to-end tests of the command: a server of its own process against a real PostgreSQL.

Marked `integration`: they need Docker, and fail without it. Run with: pytest -m integration
"""

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import ToolError

from served_tools import result_of, run_sql
from tai42_mcp_dynamic_postgres.database.connection import cursor

pytestmark = pytest.mark.integration

COMMAND = [sys.executable, "-m", "tai42_mcp_dynamic_postgres.cli.main"]


# The command, its main thread closed to both signals. Another thread takes them, so the main thread sleeps on, as it
# does when a signal comes just before its sleep.
WITH_SIGNALS_TO_ANOTHER_THREAD = """
import signal, threading
threading.Thread(target=threading.Event().wait, daemon=True).start()
signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGINT, signal.SIGTERM])
from tai42_mcp_dynamic_postgres.cli.main import main
main()
"""


def server(*arguments, log_file=None):
    """Return a client that starts the command with ``arguments`` and the test's settings, over stdio."""
    return Client(StdioTransport(COMMAND[0], [*COMMAND[1:], *arguments], env=dict(os.environ), log_file=log_file))


async def served_tools(*arguments):
    async with server(*arguments) as client:
        return {tool.name: tool for tool in await client.list_tools()}


@pytest.fixture
async def acme(db):
    """Two tables in a schema of their own, joined by a foreign key, and one row in each."""
    await run_sql(
        "DROP SCHEMA IF EXISTS acme CASCADE",
        "CREATE SCHEMA acme",
        "CREATE TABLE acme.shelves (id serial PRIMARY KEY, label text)",
        "CREATE TABLE acme.parts (id serial PRIMARY KEY, name text, shelf_id integer REFERENCES acme.shelves (id))",
        "INSERT INTO acme.shelves (label) VALUES ('left')",
        "INSERT INTO acme.parts (name, shelf_id) VALUES ('bolt', 1)",
    )
    yield
    await run_sql("DROP SCHEMA acme CASCADE")


@pytest.mark.usefixtures("acme")
async def test_each_verb_has_a_tool_and_readonly_leaves_the_reads():
    parts = {f"{verb}_acme_parts" for verb in ("select", "insert", "update", "delete")}
    assert parts <= (await served_tools()).keys()
    readonly = await served_tools("--readonly")
    assert parts & readonly.keys() == {"select_acme_parts"}
    assert [name for name in readonly if not name.startswith("select_")] == []


@pytest.mark.usefixtures("acme")
async def test_an_unfiltered_write_needs_the_flag():
    writes = {"update_acme_parts": {"data": {"name": "nut"}}, "delete_acme_parts": {}}
    async with server() as client:
        for tool, arguments in writes.items():
            with pytest.raises(ToolError, match="without a WHERE filter"):
                await client.call_tool(tool, arguments)
    async with server("--allow-unfiltered") as client:
        for tool, arguments in writes.items():
            assert (await client.call_tool(tool, arguments)).data == 1


@pytest.mark.usefixtures("acme")
async def test_the_columns_and_joins_named_on_the_command_line_shape_the_tools():
    group = "acme.parts,acme.shelves"
    ignored = ["--ignore-select-column", "name", "--ignore-select-joined-column", "label"]
    writes = ["--ignore-insert-column", "name", "--ignore-update-column", "shelf_id"]
    async with server("--select-joined", group, *ignored, *writes) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        joined = next(name for name in tools if name.startswith("select_joined_"))
        rows = result_of(await client.call_tool("select_acme_parts", {}))
        joined_rows = result_of(await client.call_tool(joined, {}))
    assert [row.keys() for row in rows] == [{"id", "shelf_id"}]
    assert "acme_parts_name" in joined_rows[0]
    assert "acme_shelves_label" not in joined_rows[0]
    inserted = json.dumps(tools["insert_acme_parts"].inputSchema)
    updated = json.dumps(tools["update_acme_parts"].inputSchema)
    assert '"name"' not in inserted
    assert '"shelf_id"' in inserted
    assert '"name"' in updated
    assert '"shelf_id"' not in updated


@pytest.mark.usefixtures("acme")
async def test_the_rows_an_insert_takes_and_gives_and_a_select_gives_are_described_without_a_reference():
    # A client follows a reference for every value of every row it checks. A filter nests in itself, so the input of a
    # tool that takes one, a select, an update or a delete, is served with its references.
    await run_sql("CREATE TABLE acme.tagged (id serial PRIMARY KEY, at timestamptz, tags text[], days date[])")
    tools = await served_tools()
    for schema, column in (
        (tools["insert_acme_tagged"].inputSchema, "tags"),
        (tools["insert_acme_tagged"].outputSchema, "id"),
        (tools["select_acme_tagged"].outputSchema, "tags"),
    ):
        assert schema is not None
        assert column in json.dumps(schema)
        assert "$ref" not in json.dumps(schema)
        assert "$defs" not in schema


@pytest.mark.usefixtures("acme")
async def test_no_overwrite_serves_the_tools_that_are_there():
    assert "select_acme_extra" not in await served_tools()
    await run_sql("CREATE TABLE acme.extra (id serial PRIMARY KEY)")
    assert "select_acme_extra" not in await served_tools("--no-overwrite")
    assert "select_acme_extra" in await served_tools()


@pytest.mark.usefixtures("acme")
async def test_a_start_that_a_column_stops_is_reported_once():
    await run_sql("ALTER TABLE acme.parts ADD words tsvector")
    ended = subprocess.run(COMMAND, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, check=False)
    assert ended.returncode == 1
    assert ended.stderr.count("Column 'words' of table 'acme.parts'") == 1


@pytest.mark.usefixtures("acme")
async def test_a_value_postgresql_refuses_is_reported_once_by_the_server(tmp_path):
    log = tmp_path / "server.log"
    async with server(log_file=log) as client:
        with pytest.raises(ToolError, match="out of range"):
            await client.call_tool("select_acme_parts", {"where": {"id": {"eq": 2**40}}})
    assert log.read_text().count("Traceback (most recent call last)") == 1


# What the server's sessions run now, and what they lock.
RUNNING = (
    "SELECT query FROM pg_stat_activity WHERE state = 'active' AND query LIKE '%acme%' AND pid <> pg_backend_pid()"
)
LOCKED = "SELECT mode FROM pg_locks WHERE relation = 'acme.parts'::regclass"

# Has every insert and update of `acme.parts` wait.
HOLD_WRITES = (
    "CREATE FUNCTION acme.hold() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_sleep(20); RETURN NEW; END $$",
    "CREATE TRIGGER hold BEFORE INSERT OR UPDATE ON acme.parts FOR EACH ROW EXECUTE FUNCTION acme.hold()",
)


async def rows_of(query):
    async with cursor() as cur:
        await cur.execute(query)
        return await cur.fetchall()


async def becomes(query, *, empty, seconds):
    """Whether ``query`` has no rows, or has some where ``empty`` is false, before ``seconds`` are over."""
    deadline = time.monotonic() + seconds
    while bool(await rows_of(query)) is empty:
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(0.02)
    return True


@pytest.mark.usefixtures("acme")
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("select_acme_slow", {}),
        ("update_acme_parts", {"data": {"name": "slow"}, "where": {"id": {"eq": 1}}}),
        ("insert_acme_parts", {"params": [{"name": "slow"}]}),
    ],
)
async def test_a_cancelled_call_ends_its_statement_in_the_database(tmp_path, tool, arguments):
    await run_sql("CREATE VIEW acme.slow AS SELECT 1 AS n, pg_sleep(20)::text AS slept", *HOLD_WRITES)
    log = tmp_path / "server.log"
    async with server(log_file=log) as client:
        request = client.session._request_id
        call = asyncio.create_task(client.call_tool(tool, arguments))
        assert await becomes(RUNNING, empty=False, seconds=10)
        await client.cancel(request)
        with pytest.raises(Exception, match="Request cancelled"):
            await call
        assert await becomes(RUNNING, empty=True, seconds=1)
        assert await becomes(LOCKED, empty=True, seconds=1)
        answer = await client.call_tool("select_acme_parts", {})
        assert [row["name"] for row in result_of(answer)] == ["bolt"]
    words = log.read_text()
    assert "Traceback" not in words
    assert "WARNING" not in words
    assert "ERROR" not in words


async def test_vector_columns_work_for_a_role_whose_search_path_misses_the_extension(db, set_settings):
    await run_sql(
        "DROP SCHEMA IF EXISTS app CASCADE",
        "DROP ROLE IF EXISTS agent",
        "CREATE SCHEMA app",
        "CREATE TABLE app.docs (id serial PRIMARY KEY, name text, embedding vector(3))",
        "CREATE ROLE agent LOGIN PASSWORD 'agent'",
        "ALTER ROLE agent SET search_path = app",
        "GRANT USAGE ON SCHEMA app TO agent",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app TO agent",
        "GRANT USAGE ON ALL SEQUENCES IN SCHEMA app TO agent",
    )
    set_settings(PG_USER="agent", PG_PASSWORD="agent")
    rows = [{"name": "x", "embedding": [1, 0, 0]}, {"name": "y", "embedding": [0, 1, 0]}]
    nearest = {"query": [0.9, 0.1, 0], "distance": "l2"}
    async with server() as client:
        await client.call_tool("insert_app_docs", {"params": rows})
        near = await client.call_tool(
            "select_app_docs", {"where": {"embedding": {"knn": nearest | {"threshold": 0.5}}}}
        )
        ordered = await client.call_tool("select_app_docs", {"order_by": [{"field": "embedding", "knn": nearest}]})
    assert [(row["name"], row["embedding"]) for row in result_of(near)] == [("x", [1.0, 0.0, 0.0])]
    assert [row["name"] for row in result_of(ordered)] == ["x", "y"]


async def test_a_database_without_pgvector_starts_without_a_word_about_it(db, tmp_path):
    await run_sql("DROP EXTENSION vector CASCADE", "CREATE TABLE IF NOT EXISTS public.plain (id int)")
    log = tmp_path / "server.log"
    async with server(log_file=log) as client:
        assert "select_public_plain" in {tool.name for tool in await client.list_tools()}
    assert "vector" not in log.read_text()


def wait_for(happened):
    """Wait until ``happened`` gives a true value; fail after a minute."""
    deadline = time.monotonic() + 60
    while not happened():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def accepts_connections(port):
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def start_command(transport, port, command=COMMAND, **settings):
    """Start ``command`` on ``transport`` with the test's settings, ``settings`` among them."""
    arguments = [] if transport == "stdio" else ["-t", transport, "--port", str(port)]
    return subprocess.Popen(
        [*command, *arguments],
        env={**os.environ, **settings},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def initialize_over_stdio(process):
    client = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}
    request = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": client}
    process.stdin.write(json.dumps(request) + "\n")
    process.stdin.flush()
    assert "serverInfo" in process.stdout.readline()


@pytest.mark.usefixtures("db", "interruptible")
@pytest.mark.parametrize(("sent", "code"), [(signal.SIGINT, 130), (signal.SIGTERM, 0)])
@pytest.mark.parametrize("transport", ["stdio", "http"])
async def test_a_server_ends_at_a_signal_with_its_code(transport, sent, code):
    port = free_port()
    process = start_command(transport, port)
    try:
        if transport == "stdio":
            initialize_over_stdio(process)
        else:
            wait_for(lambda: accepts_connections(port))
        process.send_signal(sent)
        assert process.wait(timeout=30) == code
        assert process.stderr is not None
        errors = process.stderr.read()
        assert "Aborted" not in errors
        assert "Traceback" not in errors
        # What was logged before the end is all there.
        assert "Starting MCP server" in errors
    finally:
        process.kill()
        process.communicate()


@pytest.mark.usefixtures("db", "interruptible")
@pytest.mark.parametrize(("sent", "code"), [(signal.SIGINT, 130), (signal.SIGTERM, 0)])
async def test_a_signal_that_leaves_the_loop_asleep_ends_an_idle_server(sent, code):
    process = start_command("stdio", None, command=[sys.executable, "-c", WITH_SIGNALS_TO_ANOTHER_THREAD])
    try:
        initialize_over_stdio(process)
        # Time for the loop to fall asleep, with no event to come.
        await asyncio.sleep(1)
        process.send_signal(sent)
        assert await asyncio.to_thread(process.wait, 10) == code
    finally:
        process.kill()
        process.communicate()


class Relay:
    """A relay between the server and its database, which can stop passing bytes, as a database that does not answer."""

    def __init__(self, host, port):
        self.host, self.port, self.pumps, self.passing = host, port, [], asyncio.Event()
        self.passing.set()

    async def __aenter__(self):
        self.listening = await asyncio.start_server(self.relay, "127.0.0.1", 0)
        self.listening_host, self.listening_port = self.listening.sockets[0].getsockname()
        return self

    async def __aexit__(self, *exc):
        self.listening.close()
        for pump in self.pumps:
            pump.cancel()
        await asyncio.gather(*self.pumps, return_exceptions=True)

    async def relay(self, reader, writer):
        up_reader, up_writer = await asyncio.open_connection(self.host, self.port)
        self.pumps.append(asyncio.create_task(self.pump(reader, up_writer)))
        self.pumps.append(asyncio.create_task(self.pump(up_reader, writer)))

    async def pump(self, reader, writer):
        try:
            while data := await reader.read(65536):
                await self.passing.wait()
                writer.write(data)
                await writer.drain()
        finally:
            writer.close()

    def hold(self):
        self.passing.clear()


UPDATE = {"name": "update_acme_parts", "arguments": {"data": {"name": "held"}, "where": {"id": {"eq": 1}}}}


async def call_update(process, transport, port):
    """Call ``UPDATE`` on the server of ``process`` over ``transport``; over http, wait for its answer."""
    if transport == "stdio":
        await asyncio.to_thread(initialize_over_stdio, process)
        for message in (
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/call", "params": UPDATE},
        ):
            process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        process.stdin.flush()
    else:
        await asyncio.to_thread(wait_for, lambda: accepts_connections(port))
        async with Client(f"http://127.0.0.1:{port}/mcp") as client:
            await client.call_tool(UPDATE["name"], UPDATE["arguments"])


async def end_server_and_call(process, call):
    """End ``process`` and ``call``; the end of the server fails a call that waits for its answer."""
    process.kill()
    process.communicate()
    call.cancel()
    await asyncio.gather(call, return_exceptions=True)


@pytest.mark.usefixtures("acme")
@pytest.mark.parametrize("transport", ["stdio", "http"])
async def test_a_server_ended_by_a_signal_during_a_statement_ends_the_statement(transport):
    await run_sql(*HOLD_WRITES)
    port = free_port()
    process = start_command(transport, port)
    call = asyncio.create_task(call_update(process, transport, port))
    try:
        # The server starts within this time too.
        assert await becomes(RUNNING, empty=False, seconds=60)
        process.send_signal(signal.SIGTERM)
        assert await asyncio.to_thread(process.wait, 30) == 0
        assert await becomes(RUNNING, empty=True, seconds=1)
        assert await becomes(LOCKED, empty=True, seconds=1)
        assert await rows_of("SELECT name FROM acme.parts WHERE id = 1") == [("bolt",)]
    finally:
        await end_server_and_call(process, call)


@pytest.mark.usefixtures("acme", "interruptible")
@pytest.mark.parametrize("transport", ["stdio", "http"])
async def test_a_second_signal_ends_a_server_whose_database_does_not_answer(transport):
    await run_sql(*HOLD_WRITES)
    port = free_port()
    async with Relay(os.environ["PG_HOST"], int(os.environ["PG_PORT"])) as relay:
        process = start_command(transport, port, PG_HOST=relay.listening_host, PG_PORT=str(relay.listening_port))
        call = asyncio.create_task(call_update(process, transport, port))
        try:
            assert await becomes(RUNNING, empty=False, seconds=60)
            relay.hold()
            process.send_signal(signal.SIGINT)
            # The end waits for the database's answer to the cancel of the statement.
            await asyncio.sleep(3)
            assert process.poll() is None
            process.send_signal(signal.SIGINT)
            assert await asyncio.to_thread(process.wait, 30) == 130
        finally:
            await end_server_and_call(process, call)
            # The cancel never reached the database, whose statement would hold the table to its end.
            await run_sql("SELECT pg_terminate_backend(pid) FROM pg_locks WHERE relation = 'acme.parts'::regclass")
