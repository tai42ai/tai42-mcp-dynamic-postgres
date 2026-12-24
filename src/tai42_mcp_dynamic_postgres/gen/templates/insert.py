"""Runtime helper backing the generated ``insert`` tools."""

from typing import AbstractSet, Any, List, Optional, Sequence, Tuple, Type, Union

from psycopg import sql
from pydantic import BaseModel

from tai42_mcp_dynamic_postgres.database.connection import get_connection_pool
from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValues
from tai42_mcp_dynamic_postgres.gen.templates.rows import rows_as


async def insert_tmpl(
    table: str,
    columns: ColumnValues,
    values: List[Tuple[Any, ...]],
    raise_on_conflict: bool = True,
    default_columns: Optional[Sequence[str]] = None,
    key: Optional[Type[BaseModel]] = None,
    provided_fields: Optional[Sequence[AbstractSet[str]]] = None,
) -> Union[List[BaseModel], int]:
    """Insert rows, returning the primary key of each as a ``key``.

    ``provided_fields`` is, per row, the columns the caller actually supplied
    separating an omitted field from an explicit ``null``:
    an omitted column with a database default (``default_columns``) is emitted as
    ``DEFAULT``; a supplied column always binds its value, so an explicit ``None``
    writes SQL ``NULL``. When ``provided_fields`` is ``None`` every column counts
    as supplied. A row holds its values in the order of ``columns``.
    ``key`` is the row model of the primary key, its fields' aliases the key's columns:
    the query ``RETURNING``s them and each row comes back as one ``key``. Without one
    the affected row count is returned.
    """
    if not values:
        return [] if key else 0
    key_columns = [field.alias or name for name, field in key.model_fields.items()] if key else []

    default_set = set(default_columns or [])

    params: List[Any] = []
    row_sqls: List[sql.Composable] = []
    for i, row in enumerate(values):
        provided = provided_fields[i] if provided_fields is not None else None
        cells: List[sql.Composable] = []
        for (col, column), val in zip(columns.items(), row, strict=True):
            # DEFAULT only when the caller omitted the column and it has a
            # database default; a supplied value (including None -> NULL) binds.
            omitted = provided is not None and col not in provided
            if omitted and col in default_set:
                cells.append(sql.SQL("DEFAULT"))
            else:
                cells.append(sql.Placeholder())
                params.append(column.bind(val))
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
        rows = await cur.fetchall()
    return rows_as(key_columns, rows, key)
