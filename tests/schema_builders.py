"""Helpers for building introspection structures in unit tests."""

from typing import Dict, Iterable, List, Sequence, Tuple

from tai42_mcp_dynamic_postgres.gen.column_values import ValueForm
from tai42_mcp_dynamic_postgres.gen.schema.codegen import may_hold_null
from tai42_mcp_dynamic_postgres.gen.schema.introspect import ColumnInfo, ForeignKey, TableInfo


def col(
    name: str,
    python_type: str,
    *,
    declared_as: str = "integer",
    form: ValueForm | None = None,
    has_default: bool = False,
    nullable: bool | None = None,
    readable: bool = True,
    insertable: bool = True,
    updatable: bool = True,
) -> ColumnInfo:
    if nullable is None:
        nullable = may_hold_null(python_type)
    return ColumnInfo(
        name=name,
        python_type=python_type,
        declared_as=declared_as,
        form=form,
        has_default=has_default,
        nullable=nullable,
        readable=readable,
        insertable=insertable,
        updatable=updatable,
    )


def table(
    qualified: str,
    columns: Iterable[ColumnInfo],
    *,
    pk: Sequence[str] = (),
    kind: str = "r",
    may_delete: bool = True,
) -> TableInfo:
    schema, name = qualified.split(".")
    return TableInfo(
        schema=schema, name=name, kind=kind, columns=list(columns), primary_key=list(pk), may_delete=may_delete
    )


def column_row(
    schema,
    table,
    column,
    sql_type,
    *,
    collation=None,
    kind="r",
    notnull=False,
    has_default=False,
    is_enum=False,
    **rights,
):
    """One row of the column query, with every right unless ``rights`` takes it."""
    held = {"may_delete": True, "readable": True, "insertable": True, "updatable": True} | rights
    may_delete, *of_column = held.values()
    return (
        schema,
        table,
        kind,
        may_delete,
        column,
        sql_type,
        collation,
        is_enum,
        notnull,
        notnull,
        has_default,
        *of_column,
    )


def schema(*tables: TableInfo) -> Dict[str, TableInfo]:
    return {t.qualified: t for t in tables}


def users_and_orgs() -> Tuple[Dict[str, TableInfo], List[ForeignKey]]:
    """Two tables and the foreign key that joins them."""
    tables = schema(
        table("public.users", [col("id", "int", has_default=True), col("org_id", "Optional[int]")], pk=["id"]),
        table("public.orgs", [col("id", "int", has_default=True)], pk=["id"]),
    )
    return tables, [("public.users", ["org_id"], "public.orgs", ["id"])]
