"""Column types whose values travel as the text PostgreSQL writes, which it reads back unchanged."""

from datetime import datetime, time, timedelta
from typing import Any, Optional, Type

from psycopg import AsyncConnection, DataError
from psycopg.abc import AdaptContext, Buffer
from psycopg.abc import Loader as LoaderProtocol
from psycopg.pq import Format
from psycopg.types import TypeInfo
from psycopg.types.string import TextLoader

# psycopg's own objects for these are lossy (an interval's months) or nothing JSON has a value for.
_TEXT_TYPES = ("bytea", "cidr", "inet", "interval")

# Python has no value for some that these hold, such as infinity, a year BC or the time 24:00:00, and JSON none for an
# offset with seconds, which many zones have before their standard time.
_TEMPORAL_TYPES = ("date", "time", "timetz", "timestamp", "timestamptz")

_ENUM_QUERY = "SELECT typname, oid, typarray FROM pg_catalog.pg_type WHERE typtype = 'e'"


def _loses_seconds(value: Any) -> bool:
    """Whether JSON, which writes an offset's hours and minutes alone, would make ``value`` another moment."""
    offset = value.utcoffset() if isinstance(value, (datetime, time)) else None
    return bool(offset and offset % timedelta(minutes=1))


def _python_or_text(native: Type[LoaderProtocol]) -> Type[TextLoader]:
    """Return a loader of what ``native`` loads, and of the text of a value that Python or JSON has none for."""

    class PythonOrText(TextLoader):
        def __init__(self, oid: int, context: Optional[AdaptContext] = None) -> None:
            super().__init__(oid, context)
            self._load_native = native(oid, context).load

        def load(self, data: Buffer) -> Any:
            try:
                value = self._load_native(data)
            except DataError:
                return super().load(data)
            return str(value) if _loses_seconds(value) else value

    return PythonOrText


async def register_text_types(conn: AsyncConnection[Any]) -> None:
    """Load the text types, and the elements of every enum array, as ``str`` on ``conn``.

    A temporal value is loaded as ``str`` only where Python or JSON has no value for it.
    """
    for name in _TEXT_TYPES:
        conn.adapters.register_loader(name, TextLoader)
    for name in _TEMPORAL_TYPES:
        native = conn.adapters.get_loader(conn.adapters.types[name].oid, Format.TEXT)
        if native is None:
            raise LookupError(f"psycopg has no loader for the type {name}")
        conn.adapters.register_loader(name, _python_or_text(native))
    # psycopg splits an array only when it knows the array's type.
    async with conn.transaction():
        enums = await (await conn.execute(_ENUM_QUERY)).fetchall()
    for name, oid, array_oid in enums:
        TypeInfo(name, oid, array_oid).register(conn)
