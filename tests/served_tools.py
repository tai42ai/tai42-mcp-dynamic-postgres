"""Serves the tools generated from a real schema, for the integration tests."""

from contextlib import asynccontextmanager
from unittest.mock import patch

from fastmcp import Client, FastMCP
from fastmcp.client.client import CallToolResult
from mcp.types import Tool
from psycopg import sql

from tai42_mcp_dynamic_postgres.config.settings import postgres_settings
from tai42_mcp_dynamic_postgres.core import app
from tai42_mcp_dynamic_postgres.database.connection import close_connection_pool, cursor
from tai42_mcp_dynamic_postgres.gen import loader


async def run_sql(*statements):
    """Run ``statements`` as the connected role; the next connection finds the types they made."""
    async with cursor() as cur:
        for statement in statements:
            await cur.execute(statement)
    await close_connection_pool()


@asynccontextmanager
async def database_set(name, *values):
    """Have every new connection to the database start with the setting ``name`` at ``values``."""
    database, setting = sql.Identifier(postgres_settings().db), sql.Identifier(name)
    listed = sql.SQL(", ").join(sql.Literal(value) for value in values)
    await run_sql(sql.SQL("ALTER DATABASE {} SET {} = {}").format(database, setting, listed))
    try:
        yield
    finally:
        await run_sql(sql.SQL("ALTER DATABASE {} RESET {}").format(database, setting))


async def stored(table="app.t"):
    """Return the bytes PostgreSQL holds the one row of ``table`` in, whatever a session's settings."""
    async with cursor() as cur:
        await cur.execute(sql.SQL("SELECT record_send(t) FROM {} t").format(sql.Identifier(*table.split("."))))
        return await cur.fetchone()


def result_of(answer: CallToolResult):
    """Return what a tool's ``answer`` carries."""
    assert answer.structured_content is not None
    return answer.structured_content["result"]


class ServedTools:
    """The ``tools`` of a server, by name; a call of it calls the tool it names and returns its answer."""

    def __init__(self, client: Client, tools: dict[str, Tool]):
        self._client = client
        self.tools = tools

    async def __call__(self, tool, **arguments):
        return result_of(await self._client.call_tool(tool, arguments))

    def description(self, tool):
        """Return what ``tool`` tells of itself."""
        text = self.tools[tool].description
        assert text is not None
        return text

    def returned_columns(self, tool):
        """Return the schema of each column of the rows ``tool`` returns."""
        schema = self.tools[tool].outputSchema
        assert schema is not None
        return schema["properties"]["result"]["items"]["properties"]


@asynccontextmanager
async def served(**choices):
    """Start a server of its own with ``choices``; give its tools."""
    with patch.object(app, "mcp_app", FastMCP()), patch.object(loader, "_registered_tools", {}):
        await loader.load_dynamic_tools(**choices)
        async with Client(app.mcp_app) as client:
            yield ServedTools(client, {tool.name: tool for tool in await client.list_tools()})
