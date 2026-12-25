"""Runtime helper backing the generated ``delete`` tools."""

from typing import Optional

from psycopg import sql

from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValues
from tai42_mcp_dynamic_postgres.gen.filters.builder import resolver_from_columns
from tai42_mcp_dynamic_postgres.gen.filters.models import WhereFilter
from tai42_mcp_dynamic_postgres.gen.templates.write_runner import run_filtered_write

_DELETE_SQL_TEMPLATE = "DELETE FROM {table}"


async def delete_tmpl(
    table: str,
    columns: ColumnValues,
    where: Optional[WhereFilter] = None,
    allow_unfiltered: bool = False,
) -> int:
    """Delete rows from ``table`` matching ``where`` and return the row count.

    Raises if no filter is given unless ``allow_unfiltered`` is set.
    """
    query = sql.SQL(_DELETE_SQL_TEMPLATE).format(table=sql.Identifier(*table.split(".")))
    return await run_filtered_write("delete", query, [], table, resolver_from_columns(columns), where, allow_unfiltered)
