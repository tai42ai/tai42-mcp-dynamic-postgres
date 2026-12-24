"""Shared query executor for the generated single-table and joined select tools."""

from typing import Any, List, Optional, Sequence, Tuple, Type, Union

from psycopg import AsyncCursor, sql

from tai42_mcp_dynamic_postgres.database.connection import run_read
from tai42_mcp_dynamic_postgres.gen.filters.builder import ColumnResolver, build_where_clause
from tai42_mcp_dynamic_postgres.gen.filters.models import WhereFilter
from tai42_mcp_dynamic_postgres.gen.order.builder import build_order_by_clause
from tai42_mcp_dynamic_postgres.gen.order.models import OrderByItem
from tai42_mcp_dynamic_postgres.gen.templates.rows import rows_as

# The arguments of ``run_select`` from ``where`` on, as a generated tool passes them.
RowArguments = Tuple[
    Optional[WhereFilter], Optional[List[OrderByItem]], Optional[int], Optional[int], Optional[Type[Any]]
]


async def run_select(
    query: Union[sql.SQL, sql.Composed],
    fields: Sequence[str],
    resolver: ColumnResolver,
    where: Optional[WhereFilter],
    order_by: Optional[List[OrderByItem]],
    limit: Optional[int],
    offset: Optional[int],
    model: Optional[Type[Any]],
) -> List[Any]:
    """Append WHERE/ORDER BY/LIMIT/OFFSET to a base SELECT and execute it.

    ``fields`` names the values of a row in the order ``query`` projects them: the
    query gives its columns no alias, so two of a join may come back under one name.
    Field names in ``where``/``order_by`` are validated against ``resolver``;
    values bind as parameters. Returns ``model`` instances if given, else dicts.
    A read issues no commit.
    """
    where_clause, params = build_where_clause(where, resolver)
    params = list(params)
    if where_clause is not None:
        query += sql.SQL(" WHERE ") + where_clause

    order_clause, order_params = build_order_by_clause(order_by, resolver)
    if order_clause is not None:
        query += sql.SQL(" ") + order_clause
        params.extend(order_params)

    if limit is not None:
        query += sql.SQL(" LIMIT %s")
        params.append(limit)

    if offset is not None:
        query += sql.SQL(" OFFSET %s")
        params.append(offset)

    async def read(cur: AsyncCursor[Any]) -> List[Any]:
        await cur.execute(query, params)
        return await cur.fetchall()

    return rows_as(fields, await run_read(read), model)
