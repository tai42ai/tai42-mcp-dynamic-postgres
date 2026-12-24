"""Shared executor for the generated tools that write the rows a filter selects."""

from typing import Any, List, Optional

from psycopg import sql

from tai42_mcp_dynamic_postgres.database.connection import get_connection_pool
from tai42_mcp_dynamic_postgres.gen.filters.builder import ColumnResolver, build_where_clause
from tai42_mcp_dynamic_postgres.gen.filters.models import WhereFilter


async def run_filtered_write(
    action: str,
    query: sql.Composed,
    values: List[Any],
    table: str,
    resolver: ColumnResolver,
    where: Optional[WhereFilter],
    allow_unfiltered: bool,
) -> int:
    """Append the WHERE clause to a base UPDATE or DELETE, execute it, and return the row count.

    ``values`` are the parameters ``query`` already binds. Field names in ``where``
    are validated against ``resolver``. Without a filter it raises, naming
    ``action``, unless ``allow_unfiltered`` is set.
    """
    where_clause, where_params = build_where_clause(where, resolver)
    if where_clause is not None:
        query += sql.SQL(" WHERE ") + where_clause
    elif not allow_unfiltered:
        raise ValueError(
            f"Refusing to {action} every row of {table!r} without a WHERE filter. "
            "Give a `where` that selects the rows; only the start of the server, with --allow-unfiltered, allows this."
        )

    # pool.connection() commits on success and rolls back on exception.
    pool = await get_connection_pool()
    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(query, values + where_params)
        return cur.rowcount
