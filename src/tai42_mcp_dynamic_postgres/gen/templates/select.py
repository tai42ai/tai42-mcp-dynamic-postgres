"""Runtime helper backing the generated single-table ``select`` tools."""

from collections.abc import Sequence
from typing import Any

from psycopg import sql

from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValues
from tai42_mcp_dynamic_postgres.gen.filters.builder import resolver_from_columns
from tai42_mcp_dynamic_postgres.gen.templates.select_runner import RowArguments, run_select


async def select_tmpl(
    table: str,
    columns: ColumnValues,
    *rows: *RowArguments,
    select_columns: Sequence[str] | None = None,
) -> list[Any]:
    """Select rows, projecting exactly the exposed columns.

    ``select_columns`` is the SQL projection, so hidden columns are never fetched;
    ``columns`` is the full allowlist ``where``/``order_by`` may reference, so a
    hidden column can still be filtered without being returned. Omitting
    ``select_columns`` projects the whole allowlist; an empty projection raises.
    ``rows`` are the arguments of ``run_select`` from ``where`` on.
    """
    projection = list(columns if select_columns is None else select_columns)
    if not projection:
        raise ValueError(f"Refusing to build a SELECT on {table!r} with no columns to project.")
    projection_sql = sql.SQL(", ").join(sql.Identifier(col) for col in projection)
    query = sql.SQL("SELECT {} FROM {}").format(projection_sql, sql.Identifier(*table.split(".")))
    return await run_select(query, projection, resolver_from_columns(columns), *rows)
