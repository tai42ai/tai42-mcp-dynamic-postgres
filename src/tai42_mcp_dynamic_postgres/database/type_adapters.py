"""psycopg loaders registered on each pooled connection."""

from typing import Any, List

from psycopg import AsyncConnection
from psycopg.abc import Buffer
from psycopg.adapt import Loader
from psycopg.rows import tuple_row

from tai42_mcp_dynamic_postgres.database.text_types import register_text_types


class VectorLoader(Loader):
    """Loads a pgvector value into a list of floats."""

    def load(self, data: Buffer) -> List[float]:
        """Parse a ``[x,y,z]`` pgvector text value into a list of floats."""
        s = bytes(data).decode("utf-8")
        if s.startswith("[") and s.endswith("]"):
            values = s[1:-1].split(",")
            return [float(x.strip()) for x in values if x.strip()]
        raise ValueError(f"Invalid vector format: {s}")


# The type stands in the extension's schema. Where the search path misses that schema, it is appended for the session:
# last, so no name the role already resolves changes its meaning.
_VECTOR_TYPE_QUERY = """
    SELECT t.oid,
           CASE WHEN NOT pg_catalog.pg_type_is_visible(t.oid) THEN
               pg_catalog.set_config(
                   'search_path',
                   pg_catalog.concat_ws(
                       ', ',
                       nullif(pg_catalog.current_setting('search_path'), ''),
                       pg_catalog.quote_ident(n.nspname)
                   ),
                   false
               )
           END
    FROM pg_catalog.pg_extension e
        JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace
        JOIN pg_catalog.pg_type t ON t.typnamespace = n.oid AND t.typname = 'vector'
    WHERE e.extname = 'vector';
"""


async def register_vector_as_list(conn: AsyncConnection[Any]) -> None:
    """Load pgvector values as lists on ``conn``, where the type and its operators then resolve by their bare names.

    A database without the extension has no such value, and nothing is registered.
    """
    # The setting outlives the transaction only when it commits.
    async with conn.transaction(), conn.cursor(row_factory=tuple_row) as cur:
        await cur.execute(_VECTOR_TYPE_QUERY)
        vector_type = await cur.fetchone()
    if vector_type is not None:
        conn.adapters.register_loader(vector_type[0], VectorLoader)


async def register_types_loaders(conn: AsyncConnection[Any]) -> None:
    """Register every custom loader on a newly configured connection."""
    await register_vector_as_list(conn)
    await register_text_types(conn)
