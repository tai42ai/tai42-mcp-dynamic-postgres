import os
import signal

import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from tai42_mcp_dynamic_postgres.config.settings import postgres_settings

# FastMCP reads its settings once, as a test module imports it: the shell's, whatever the case of a variable's name, and
# those of a .env file in the folder of the start, unless a variable names another file.
for name in [name for name in os.environ if name.upper().startswith("FASTMCP_")]:
    del os.environ[name]
os.environ["FASTMCP_ENV_FILE"] = os.devnull


@pytest.fixture
def set_settings(monkeypatch):
    """Return a function that sets variables, or with None unsets them, and has the settings read again."""

    def apply(**variables):
        for name, value in variables.items():
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)
        postgres_settings.cache_clear()

    yield apply
    postgres_settings.cache_clear()


@pytest.fixture(autouse=True)
def own_settings(set_settings, monkeypatch, tmp_path):
    """Start each test in a folder of its own, its tools folder too, with these settings and none of the shell's."""
    monkeypatch.chdir(tmp_path)
    # libpq reads names of its own, such as PGTZ; the settings are read whatever the case of a variable's name.
    shell = {name: None for name in os.environ if name.upper().startswith("PG") or name.upper() == "TOOLS_DIR"}
    own = {"PG_DB": "test_db", "PG_USER": "test_user", "PG_PASSWORD": "test_password", "TOOLS_DIR": str(tmp_path)}
    set_settings(**shell | own)


@pytest.fixture
def interruptible():
    """Have an interrupt reach the test and the processes it starts; a shell's background job ignores it."""
    handler = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, handler)


@pytest.fixture
def resolver():
    """The columns the filter and order tests name."""
    from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValue
    from tai42_mcp_dynamic_postgres.gen.filters.builder import resolver_from_columns

    columns = {"id": ColumnValue(int), "name": ColumnValue(str), "embedding": ColumnValue(list[float], "vector")}
    return resolver_from_columns(columns)


@pytest.fixture(scope="module")
def pg_dsn(request):
    """The conninfo of a PostgreSQL of the test module's own, in Docker, with pgvector; a test may name the image."""
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer(getattr(request, "param", "pgvector/pgvector:pg16")) as pg:
        yield make_conninfo(
            host=pg.get_container_host_ip(),
            port=pg.get_exposed_port(5432),
            dbname=pg.dbname,
            user=pg.username,
            password=pg.password,
        )


@pytest.fixture
async def db(pg_dsn, set_settings):
    """Point the settings at ``pg_dsn``, with the ``vector`` type there; close the pool after the test."""
    from tai42_mcp_dynamic_postgres.database.connection import close_connection_pool, cursor

    server = conninfo_to_dict(pg_dsn)
    set_settings(
        PG_HOST=server["host"],
        PG_PORT=str(server["port"]),
        PG_DB=server["dbname"],
        PG_USER=server["user"],
        PG_PASSWORD=server["password"],
    )
    await close_connection_pool()

    async with cursor() as cur:
        await cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
        await cur.connection.commit()

    yield

    await close_connection_pool()
