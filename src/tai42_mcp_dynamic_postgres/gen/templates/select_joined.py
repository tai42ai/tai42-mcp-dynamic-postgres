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


def _absent_sql(table_parts: List[str], key: JoinKey) -> sql.Composed:
    """Return the predicate that a column of ``key`` is null in the table joined before that of ``table_parts``."""
    earlier = [right if left[:-1] == table_parts else left for left, right in key]
    return sql.SQL(" OR ").join(sql.SQL("{} IS NULL").format(sql.Identifier(*column)) for column in earlier)


def _joined_on(table_parts: List[str], keys: List[JoinKey]) -> sql.Composable:
    """Return what the table is joined on: with one key, the key.

    With several, a row joins where one holds and none fails, a key to an earlier table whose columns of it are
    null there neither holding nor failing.
    """
    if len(keys) == 1:
        return _key_sql(keys[0])
    held: List[sql.Composable] = []
    absent: List[sql.Composable] = []
    for key in keys:
        several = sql.SQL("({})" if len(key) > 1 else "{}")
        held.append(several.format(_key_sql(key)))
        absent.append(several.format(_absent_sql(table_parts, key)))
    not_failed = [sql.SQL("({} OR {})").format(*pair) for pair in zip(held, absent, strict=True)]
    return sql.SQL(" AND ").join([sql.SQL("({})").format(sql.SQL(" OR ").join(held)), *not_failed])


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
