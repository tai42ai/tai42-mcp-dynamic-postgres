"""Runtime helper backing the generated ``select_joined`` tools."""

from typing import Any, List

from psycopg import sql

from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValues
from tai42_mcp_dynamic_postgres.gen.filters.builder import resolver_from_select_items
from tai42_mcp_dynamic_postgres.gen.joins import JoinKey, JoinStep, SelectItem
from tai42_mcp_dynamic_postgres.gen.templates.select_runner import RowArguments, run_select


def _key_sql(key: JoinKey) -> sql.Composed:
    """Return the predicate of one foreign key."""
    return sql.SQL(" AND ").join(
        sql.SQL("{} = {}").format(sql.Identifier(*left), sql.Identifier(*right)) for left, right in key
    )


def _joined_on(table_parts: List[str], keys: List[JoinKey]) -> sql.Composable:
    """Return what the table of ``table_parts`` is joined on: its first key, and each other one.

    Another key does not count in a row where the earlier table's columns of it are null: that table has no row
    there, and the joined one would be lost with it.
    """
    first, *others = keys
    on_sql = _key_sql(first)
    for key in others:
        earlier = [right if left[:-1] == table_parts else left for left, right in key]
        absent = sql.SQL(" OR ").join(sql.SQL("{} IS NULL").format(sql.Identifier(*column)) for column in earlier)
        on_sql += sql.SQL(" AND ({} OR {})").format(_key_sql(key), absent)
    return on_sql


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
    # absent from ``select_items``); a ``SELECT`` with no columns would answer
    # rows that hold nothing, so fail loudly instead.
    if not select_items:
        raise ValueError("Refusing to build a joined SELECT with no columns to project.")
    # The SELECT list, FROM table, and every JOIN identifier are emitted as
    # quoted ``sql.Identifier`` composables (never raw text), so reserved words
    # and mixed-case identifiers produce valid SQL.
    select_sql = sql.SQL("SELECT ") + sql.SQL(", ").join(sql.Identifier(*parts) for parts, _ in select_items)
    query: sql.Composed = select_sql + sql.SQL(" FROM {}").format(sql.Identifier(*from_parts))
    for table_parts, keys in joins:
        query += sql.SQL(" LEFT JOIN {} ON {}").format(sql.Identifier(*table_parts), _joined_on(table_parts, keys))

    fields = [alias for _, alias in select_items]
    return await run_select(query, fields, resolver_from_select_items(select_items, columns), *rows)
