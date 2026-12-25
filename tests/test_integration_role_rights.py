"""The tools a role gets are the ones its rights in a real PostgreSQL let work."""

import psycopg
import pytest
from fastmcp.exceptions import ToolError

from served_tools import run_sql, served
from tai42_mcp_dynamic_postgres.database.connection import close_connection_pool

pytestmark = pytest.mark.integration


@pytest.fixture
async def as_agent(db, set_settings):
    """Return a function that makes the schema of the test as its owner, then connects as a role with rights."""

    async def connect(*statements):
        await run_sql(
            "DROP SCHEMA IF EXISTS app, hidden CASCADE",
            "DROP ROLE IF EXISTS agent",
            "CREATE ROLE agent LOGIN PASSWORD 'made up'",
            "REVOKE ALL ON SCHEMA public FROM PUBLIC",
            "CREATE SCHEMA app",
            "CREATE SCHEMA hidden",
            "GRANT USAGE ON SCHEMA app TO agent",
            *statements,
        )
        set_settings(PG_USER="agent", PG_PASSWORD="made up")
        await close_connection_pool()

    return connect


async def test_only_what_the_role_may_use_has_a_tool(as_agent):
    await as_agent(
        "CREATE TABLE app.ev (id serial PRIMARY KEY, n int)",
        "CREATE TABLE app.log (n int)",
        "CREATE TABLE app.none (n int)",
        # No name and no type of what the role may not use stops the start.
        'CREATE TABLE app."not safe" (words tsvector)',
        "CREATE TABLE hidden.words (words tsvector)",
        "GRANT SELECT ON hidden.words TO agent",
        "GRANT SELECT ON app.ev TO agent",
        "GRANT SELECT, INSERT, DELETE ON app.log TO agent",
    )
    async with served() as call:
        assert set(call.tools) == {"select_app_ev", "select_app_log", "insert_app_log", "delete_app_log"}
        assert await call("insert_app_log", params=[{"n": 1}, {"n": 2}]) == 2
        assert await call("delete_app_log", where={"n": {"eq": 1}}) == 1
        assert await call("select_app_ev") == []


async def test_a_role_with_rights_on_some_columns_gets_tools_that_work(as_agent):
    await as_agent(
        "CREATE TABLE app.ev (id int PRIMARY KEY DEFAULT 7, n int, state text, secret text, words tsvector)",
        "GRANT SELECT (n, state), INSERT (n, secret), UPDATE (state) ON app.ev TO agent",
        "GRANT DELETE ON app.ev TO agent",
    )
    async with served() as call:
        # The key cannot be read, so the insert counts.
        assert await call("insert_app_ev", params=[{"n": 1, "secret": "x"}]) == 1
        assert await call("update_app_ev", data={"state": "new"}, where={"n": {"eq": 1}}) == 1
        assert await call("select_app_ev") == [{"n": 1, "state": "new"}]
        with pytest.raises(ToolError, match="Unknown filter field 'secret'"):
            await call("delete_app_ev", where={"secret": {"eq": "x"}})
        assert await call("delete_app_ev", where={"state": {"eq": "new"}}) == 1


async def test_a_role_that_reads_no_column_writes_every_row_where_the_start_allows_it(as_agent):
    await as_agent(
        "CREATE TABLE app.ev (n int, words tsvector)",
        "CREATE TABLE app.log (n int, words tsvector)",
        "INSERT INTO app.ev VALUES (1), (2)",
        "INSERT INTO app.log VALUES (1), (2), (3)",
        "GRANT UPDATE (n), DELETE ON app.ev TO agent",
        "GRANT DELETE ON app.log TO agent",
    )
    async with served() as call:
        assert call.tools == {}
    async with served(allow_unfiltered=True) as call:
        assert set(call.tools) == {"update_app_ev", "delete_app_ev", "delete_app_log"}
        with pytest.raises(ToolError, match="Unknown filter field 'n'"):
            await call("delete_app_ev", where={"n": {"eq": 1}})
        assert await call("update_app_ev", data={"n": 5}) == 2
        assert await call("delete_app_ev") == 2
        assert await call("delete_app_log") == 3


async def test_a_type_without_a_mapping_stops_the_start_until_the_role_loses_the_column(as_agent, pg_dsn):
    await as_agent("CREATE TABLE app.docs (id int, words tsvector)", "GRANT SELECT ON app.docs TO agent")
    with pytest.raises(ValueError, match=r"Column 'words' of table 'app.docs'.*'tsvector'"):
        async with served():
            pass
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as owner:
        await owner.execute("REVOKE SELECT ON app.docs FROM agent")
        await owner.execute("GRANT SELECT (id) ON app.docs TO agent")
    async with served() as call:
        assert await call("select_app_docs") == []


async def test_a_view_of_an_extension_has_no_tool_and_stops_no_start(as_agent):
    # The extension grants its view, which has a column of type oid, to PUBLIC.
    await as_agent(
        "CREATE EXTENSION pg_stat_statements SCHEMA app",
        "CREATE TABLE app.ev (id int)",
        "CREATE VIEW app.calls AS SELECT query FROM app.pg_stat_statements",
        "GRANT SELECT ON app.ev, app.calls TO agent",
    )
    async with served() as call:
        assert set(call.tools) == {"select_app_ev", "select_app_calls"}


async def test_a_join_of_a_table_that_has_no_select_tool_says_which_have_none(as_agent):
    await as_agent(
        "CREATE TABLE app.ev (id int)",
        "CREATE TABLE app.brought (id int)",
        "CREATE EXTENSION hstore SCHEMA app",
        "ALTER EXTENSION hstore ADD TABLE app.brought",
        "CREATE FOREIGN DATA WRAPPER elsewhere",
        "CREATE SERVER elsewhere FOREIGN DATA WRAPPER elsewhere",
        "CREATE FOREIGN TABLE app.far (id int) SERVER elsewhere",
        "CREATE TABLE app.unread (id int)",
        "GRANT SELECT ON app.ev, app.brought, app.far TO agent",
    )
    for name in ("app.brought", "app.far", "app.unread"):
        with pytest.raises(ValueError, match="has no select tool") as refusal:
            async with served(select_joined=[["app.ev", name]]):
                pass
        message = str(refusal.value)
        assert message.startswith(f"--select-joined names '{name}', which has no select tool. ")
        assert message.endswith(
            " A table is named with its schema, as in public.events, and has one only where the connected "
            "role (PG_USER) may SELECT from it; a foreign table and a table an extension brings have none."
        )


async def test_a_search_path_without_the_schemas_of_the_types_changes_no_tool(as_agent):
    await as_agent(
        "CREATE TYPE hidden.state AS ENUM ('new')",
        "CREATE TABLE app.points (id serial PRIMARY KEY, at vector(2), state hidden.state, states hidden.state[])",
        "GRANT USAGE ON SCHEMA public, hidden TO agent",
        "GRANT SELECT, INSERT, UPDATE ON app.points TO agent",
        "GRANT USAGE ON ALL SEQUENCES IN SCHEMA app TO agent",
        "ALTER ROLE agent SET search_path = app",
    )
    near, far = ({"at": at, "state": "new", "states": ["new", None]} for at in ([1.0, 0.0], [5.0, 0.0]))
    async with served() as call:
        assert await call("insert_app_points", params=[far, near]) == [{"id": 1}, {"id": 2}]
        order = [{"field": "at", "knn": {"query": [0, 0]}}]
        assert await call("select_app_points", order_by=order) == [{"id": 2, **near}, {"id": 1, **far}]
        assert await call("update_app_points", data={"at": [0.0, 1.0]}, where={"id": {"eq": 1}}) == 1
        where = {"at": {"knn": {"query": [0, 1], "threshold": 0.5}}}
        assert [row["id"] for row in await call("select_app_points", where=where)] == [1]


async def test_a_temporary_table_of_another_session_has_no_tool(db, pg_dsn):
    await run_sql("DROP SCHEMA IF EXISTS app, hidden CASCADE")
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as other:
        await other.execute("CREATE TEMP TABLE scratch (words tsvector)")
        async with served() as call:
            assert [name for name in call.tools if "scratch" in name] == []
