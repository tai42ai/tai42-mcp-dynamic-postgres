"""Runtime helper backing the generated ``insert`` tools."""

from typing import Any, List, Optional, Sequence, Type, Union

from psycopg import sql
from pydantic import BaseModel

from tai42_mcp_dynamic_postgres.database.connection import get_connection_pool
from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValues, given_values
from tai42_mcp_dynamic_postgres.gen.templates.rows import rows_as


async def insert_tmpl(
    table: str,
    columns: ColumnValues,
    rows: Sequence[BaseModel],
    raise_on_conflict: bool = True,
    key: Optional[Type[BaseModel]] = None,
) -> Union[List[BaseModel], int]:
    """Insert rows, returning the primary key of each as a ``key``.

    A column that a row does not give is written as ``DEFAULT``, which is ``NULL``
    where the column has no default; an explicit null is written as ``NULL``.
    ``key`` is the row model of the primary key, its fields' aliases the key's columns:
    the query ``RETURNING``s them and each row comes back as one ``key``. Without one
    the affected row count is returned.
    """
    if not rows:
        return [] if key else 0
    key_columns = [field.alias or name for name, field in key.model_fields.items()] if key else []

    params: List[Any] = []
    row_sqls: List[sql.Composable] = []
    for row in rows:
        bound = {col: columns[col].bind(value) for col, value in given_values(row).items()}
        params.extend(bound[col] for col in columns if col in bound)
        cells = [sql.Placeholder() if col in bound else sql.SQL("DEFAULT") for col in columns]
        row_sqls.append(sql.SQL("({})").format(sql.SQL(", ").join(cells)))

    conflict_clause = sql.SQL("") if raise_on_conflict else sql.SQL("ON CONFLICT DO NOTHING")

    query = sql.SQL("INSERT INTO {table} ({columns}) VALUES {values} {conflict}").format(
        table=sql.Identifier(*table.split(".")),
        columns=sql.SQL(", ").join(sql.Identifier(col) for col in columns),
        values=sql.SQL(", ").join(row_sqls),
        conflict=conflict_clause,
    )
    if key_columns:
        query = query + sql.SQL(" RETURNING ") + sql.SQL(", ").join(sql.Identifier(col) for col in key_columns)

    # pool.connection() commits on success and rolls back on exception.
    pool = await get_connection_pool()
    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(query, params)
        if key is None:
            return cur.rowcount
        keys = await cur.fetchall()
    return rows_as(key_columns, keys, key)
