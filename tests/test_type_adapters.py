"""Unit tests for psycopg type-adapter registration: the vector loader, the text
types, and the combined loader registration. The connection is stubbed.
"""

import datetime
from contextlib import asynccontextmanager
from types import SimpleNamespace

import psycopg
import pytest
from psycopg.adapt import AdaptersMap
from psycopg.pq import Format


def test_vector_loader_parses_literal():
    from tai42_mcp_dynamic_postgres.database.type_adapters import VectorLoader

    loader = VectorLoader.__new__(VectorLoader)
    assert loader.load(b"[1.0,2.5,3.0]") == [1.0, 2.5, 3.0]
    with pytest.raises(ValueError, match="Invalid vector format"):
        loader.load(b"1,2,3")


class _FakeAdapters:
    def __init__(self):
        self.loaders = []

    def register_loader(self, oid, loader):
        self.loaders.append((oid, loader))


class _FakeAdaptConn:
    """A connection of a database whose catalogue answers ``vector_type`` for the pgvector type."""

    def __init__(self, vector_type=None):
        self.adapters = _FakeAdapters()
        self.vector_type = vector_type

    @asynccontextmanager
    async def transaction(self):
        yield

    @asynccontextmanager
    async def cursor(self, **_options):
        yield self

    async def execute(self, _query):
        pass

    async def fetchone(self):
        return self.vector_type


def _without_text_types(monkeypatch):
    async def register_nothing(_conn):
        pass

    monkeypatch.setattr("tai42_mcp_dynamic_postgres.database.type_adapters.register_text_types", register_nothing)


async def test_a_database_without_pgvector_gets_no_vector_loader_and_no_warning(monkeypatch, caplog):
    from tai42_mcp_dynamic_postgres.database.type_adapters import register_types_loaders

    _without_text_types(monkeypatch)
    conn = _FakeAdaptConn()
    await register_types_loaders(conn)
    assert conn.adapters.loaders == []
    assert caplog.records == []


async def test_the_vector_type_is_loaded_as_a_list(monkeypatch):
    from tai42_mcp_dynamic_postgres.database.type_adapters import VectorLoader, register_types_loaders

    _without_text_types(monkeypatch)
    conn = _FakeAdaptConn(vector_type=(4242, None))
    await register_types_loaders(conn)
    assert conn.adapters.loaders == [(4242, VectorLoader)]


class _CatalogueConn:
    """A connection with psycopg's own adapters, of a database with one enum."""

    def __init__(self):
        self.adapters = AdaptersMap(psycopg.adapters)

    @asynccontextmanager
    async def transaction(self):
        yield

    async def execute(self, _query):
        async def fetchall():
            return [("mood", 4242, 4243)]

        return SimpleNamespace(fetchall=fetchall)


@pytest.mark.parametrize(
    ("sql_type", "text", "loaded"),
    [
        ("inet", b"10.0.0.1", "10.0.0.1"),
        ("date", b"2024-01-02", datetime.date(2024, 1, 2)),
        ("date", b"infinity", "infinity"),
        ("timestamp", b"0044-03-15 00:00:00 BC", "0044-03-15 00:00:00 BC"),
        ("time", b"24:00:00", "24:00:00"),
        ("timetz", b"12:00:00+00:44:30", "12:00:00+00:44:30"),
        ("timetz", b"12:00:00+05:30", datetime.time(12, tzinfo=datetime.timezone(datetime.timedelta(minutes=330)))),
        ("mood", b"ok", "ok"),
    ],
)
async def test_a_value_is_text_where_python_has_none_for_it(sql_type, text, loaded):
    from tai42_mcp_dynamic_postgres.database.text_types import register_text_types

    conn = _CatalogueConn()
    await register_text_types(conn)
    oid = conn.adapters.types[sql_type].oid
    loader = conn.adapters.get_loader(oid, Format.TEXT) or conn.adapters.get_loader(0, Format.TEXT)
    assert loader(oid).load(text) == loaded
