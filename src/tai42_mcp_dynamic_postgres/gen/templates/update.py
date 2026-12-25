"""Runtime helper backing the generated ``update`` tools."""

from typing import Optional

from psycopg import sql
from pydantic import BaseModel

from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValues, given_values
from tai42_mcp_dynamic_postgres.gen.filters.builder import resolver_from_columns
from tai42_mcp_dynamic_postgres.gen.filters.models import WhereFilter
from tai42_mcp_dynamic_postgres.gen.templates.write_runner import run_filtered_write


async def update_tmpl(
    table: str,
    columns: ColumnValues,
    written: ColumnValues,
    data: BaseModel,
    where: Optional[WhereFilter] = None,
    allow_unfiltered: bool = False,
) -> int:
    """Update rows of ``table`` with the fields set on ``data`` and return the row count.

    ``where`` may name ``columns``, and ``data`` holds fields of ``written``, which
    may be columns the role cannot read. Only supplied fields are written; raises on an empty payload, and raises for
    a missing filter unless ``allow_unfiltered`` is set.
    """
    # Only columns the caller actually supplied are updated; an omitted field is
    # left untouched, while an explicit null is kept so it writes SET col = NULL.
    update_fields = given_values(data)
    if not update_fields:
        raise ValueError(f"No fields provided to update on {table!r}; supply at least one field in `data`.")

    set_clauses = [sql.SQL("{} = %s").format(sql.Identifier(k)) for k in update_fields]
    set_values = [written[name].bind(value) for name, value in update_fields.items()]

    query = sql.SQL("UPDATE {table} SET ").format(table=sql.Identifier(*table.split(".")))
    query += sql.SQL(", ").join(set_clauses)

    resolver = resolver_from_columns(columns)
    return await run_filtered_write("update", query, set_values, table, resolver, where, allow_unfiltered)
