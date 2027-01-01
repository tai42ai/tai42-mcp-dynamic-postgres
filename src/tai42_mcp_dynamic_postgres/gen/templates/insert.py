"""Runtime helper backing the generated ``insert`` tools."""

from collections.abc import Sequence
from typing import Any, overload

from psycopg import AsyncCursor, sql
from pydantic import BaseModel

from tai42_mcp_dynamic_postgres.database.connection import run_write
from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValues, given_values
from tai42_mcp_dynamic_postgres.gen.templates.rows import rows_as


@overload
async def insert_tmpl[Key: BaseModel](
    table: str,
    columns: ColumnValues,
    rows: Sequence[BaseModel],
    raise_on_conflict: bool = True,
    *,
    key: type[Key],
) -> list[Key]: ...
@overload
async def insert_tmpl(
    table: str,
    columns: ColumnValues,
    rows: Sequence[BaseModel],
    raise_on_conflict: bool = True,
    key: None = None,
) -> int: ...
async def insert_tmpl[Key: BaseModel](
    table: str,
    columns: ColumnValues,
    rows: Sequence[BaseModel],
    raise_on_conflict: bool = True,
    key: type[Key] | None = None,
) -> list[Key] | int:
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

    params: list[Any] = []
    row_sqls: list[sql.Composable] = []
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

    async def write(cur: AsyncCursor[Any]) -> tuple[int, list[Any]]:
        await cur.execute(query, params)
        return cur.rowcount, await cur.fetchall() if key else []

    count, keys = await run_write(write)
    return rows_as(key_columns, keys, key) if key else count
