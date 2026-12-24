"""Runtime helper backing the generated ``select_joined`` tools."""

from typing import Any, List

from psycopg import sql

from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValues
from tai42_mcp_dynamic_postgres.gen.filters.builder import resolver_from_select_items
from tai42_mcp_dynamic_postgres.gen.joins import JoinCondition, JoinKey, JoinStep, SelectItem, own_and_earlier
from tai42_mcp_dynamic_postgres.gen.templates.select_runner import RowArguments, run_select

_AND = sql.SQL(" AND ")
_OR = sql.SQL(" OR ")


def _key_sql(predicates: List[JoinCondition]) -> sql.Composed:
    """Return the predicate of one foreign key."""
    return _AND.join(
        sql.SQL("{} = {}").format(sql.Identifier(*left), sql.Identifier(*right)) for left, right in predicates
    )


def _held_sql(predicates: List[JoinCondition]) -> sql.Composed:
    """Return the predicate of one foreign key as an operand of ``OR``."""
    return sql.SQL("({})" if len(predicates) > 1 else "{}").format(_key_sql(predicates))


def _absent_sql(nullable: List[List[str]]) -> sql.Composed:
    """Return the test that a column of ``nullable`` is null, as an operand of ``OR``."""
    tests = _OR.join(sql.SQL("{} IS NULL").format(sql.Identifier(*column)) for column in nullable)
    return sql.SQL("({})" if len(nullable) > 1 else "{}").format(tests)


def _one_holds(table_parts: List[str], keys: List[JoinKey]) -> sql.Composable:
    """Return the clause that at least one of ``keys`` holds, given that none fails."""
    for predicates, nullable, _ in keys:
        if not nullable:
            return _key_sql(predicates)
    # The earlier table's column of each key and what it is declared as, by the names of the joined table's own.
    earlier = [
        {
            own[-1]: (column, declared)
            for (own, column), declared in zip(own_and_earlier(table_parts, predicates), declared_as, strict=True)
        }
        for predicates, _, declared_as in keys
    ]
    same_columns = all(columns.keys() == earlier[0].keys() for columns in earlier)
    if not same_columns or any(len({columns[own][1] for columns in earlier}) > 1 for own in earlier[0]):
        return sql.SQL("({})").format(_OR.join(_held_sql(predicates) for predicates, *_ in keys))
    present = [
        _AND.join(sql.SQL("{} IS NOT NULL").format(sql.Identifier(*column)) for column in nullable)
        for _, nullable, _ in keys
    ]
    equalities: List[sql.Composable] = []
    for own in earlier[0]:
        whens = sql.SQL(" ").join(
            sql.SQL("WHEN {} THEN {}").format(test, sql.Identifier(*columns[own][0]))
            for test, columns in zip(present, earlier, strict=True)
        )
        equalities.append(sql.SQL("CASE {} END = {}").format(whens, sql.Identifier(*table_parts, own)))
    return _AND.join(equalities)


def _joined_on(table_parts: List[str], keys: List[JoinKey]) -> sql.Composable:
    """Return what the table is joined on: a row joins where one key holds and none fails.

    A key whose columns in the earlier table are null there neither holds nor fails. PostgreSQL hashes a join only
    on a plain equality between its two sides, so "one holds" is written as such an equality where the keys allow
    one: a key that holds in every row (one to a table that always has a row and a value there, or the only key)
    says it alone; keys that all name the same columns of the table, each from earlier columns declared alike, say
    it as those columns = the first present key's value (a CASE has one type and one collation of its own, so one
    over columns declared unlike is not the keys' equalities); otherwise it is the keys' disjunction, joined by
    nested loop.
    """
    if len(keys) == 1:
        return _key_sql(keys[0][0])
    none_fails = [
        sql.SQL("({} OR {})").format(_held_sql(predicates), _absent_sql(nullable))
        for predicates, nullable, _ in keys
        if nullable
    ]
    return _AND.join([_one_holds(table_parts, keys), *none_fails])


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
