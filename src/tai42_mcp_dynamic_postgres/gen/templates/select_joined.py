"""Runtime helper backing the generated ``select_joined`` tools."""

from typing import Any, List

from psycopg import sql

from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValues
from tai42_mcp_dynamic_postgres.gen.filters.builder import resolver_from_select_items
from tai42_mcp_dynamic_postgres.gen.joins import JoinStep, SelectItem
from tai42_mcp_dynamic_postgres.gen.templates.select_runner import RowArguments, run_select


async def select_joined_tmpl(
    select_items: List[SelectItem],
    columns: ColumnValues,
    from_parts: List[str],
    joins: List[JoinStep],
    *rows: *RowArguments,
) -> List[Any]:
    """Run the joined SELECT and return rows as ``model`` instances (or dicts).

    ``rows`` are the arguments of ``run_select`` from ``where`` on; their fields
    are the aliases of ``select_items``, by which ``columns`` names each column too.
    """
    # Every exposed column is projected explicitly (ignored columns are already
    # absent from ``select_items``); an empty projection would build an invalid
    # ``SELECT`` with no columns, so fail loudly instead.
    if not select_items:
        raise ValueError("Refusing to build a joined SELECT with no columns to project.")
    # The SELECT list, FROM table, and every JOIN identifier are emitted as
    # quoted ``sql.Identifier`` composables (never raw text), so reserved words
    # and mixed-case identifiers produce valid SQL.
    select_sql = sql.SQL("SELECT ") + sql.SQL(", ").join(sql.Identifier(*parts) for parts, _ in select_items)
    query: sql.Composed = select_sql + sql.SQL(" FROM {}").format(sql.Identifier(*from_parts))
    for table_parts, conditions in joins:
        on_sql = sql.SQL(" AND ").join(
            sql.SQL("{} = {}").format(sql.Identifier(*left), sql.Identifier(*right)) for left, right in conditions
        )
        query += sql.SQL(" LEFT JOIN {} ON ").format(sql.Identifier(*table_parts)) + on_sql

    fields = [alias for _, alias in select_items]
    return await run_select(query, fields, resolver_from_select_items(select_items, columns), *rows)
