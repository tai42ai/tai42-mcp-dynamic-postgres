"""Unit tests for psycopg type-adapter registration: the vector loader and the text
types, each without the other. The connection is stubbed.
"""

import datetime
from unittest.mock import AsyncMock, MagicMock

import psycopg
import pytest
from psycopg import AsyncConnection, AsyncCursor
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


def _connection_of_a_vector_type(vector_type=None):
    """Return a connection of a database whose catalogue answers ``vector_type`` for the pgvector type."""
    conn = MagicMock(spec=AsyncConnection, adapters=_FakeAdapters())
    conn.cursor.return_value.__aenter__.return_value = AsyncMock(
        spec=AsyncCursor, fetchone=AsyncMock(return_value=vector_type)
    )
    return conn


def _without_text_types(monkeypatch):
    async def register_nothing(_conn):
        pass

    monkeypatch.setattr("tai42_mcp_dynamic_postgres.database.type_adapters.register_text_types", register_nothing)


async def test_a_database_without_pgvector_gets_no_vector_loader_and_no_warning(monkeypatch, caplog):
    from tai42_mcp_dynamic_postgres.database.type_adapters import register_types_loaders

    _without_text_types(monkeypatch)
    conn = _connection_of_a_vector_type()
    await register_types_loaders(conn)
    assert conn.adapters.loaders == []
    assert caplog.records == []


async def test_the_vector_type_is_loaded_as_a_list(monkeypatch):
    from tai42_mcp_dynamic_postgres.database.type_adapters import VectorLoader, register_types_loaders

    _without_text_types(monkeypatch)
    conn = _connection_of_a_vector_type((4242, None))
    await register_types_loaders(conn)
    assert conn.adapters.loaders == [(4242, VectorLoader)]


def _connection_of_an_enum():
    """Return a connection with psycopg's own adapters, of a database with one enum."""
    conn = MagicMock(spec=AsyncConnection, adapters=AdaptersMap(psycopg.adapters))
    conn.execute.return_value = AsyncMock(spec=AsyncCursor, fetchall=AsyncMock(return_value=[("mood", 4242, 4243)]))
    return conn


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

    conn = _connection_of_an_enum()
    await register_text_types(conn)
    oid = conn.adapters.types[sql_type].oid
    loader = conn.adapters.get_loader(oid, Format.TEXT) or conn.adapters.get_loader(0, Format.TEXT)
    assert loader is not None
    assert loader(oid).load(text) == loaded
