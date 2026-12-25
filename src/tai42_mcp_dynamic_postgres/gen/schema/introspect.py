"""Introspect a live PostgreSQL schema into table, column, and foreign-key models."""

import re
from dataclasses import dataclass
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from tai42_mcp_dynamic_postgres.database.connection import cursor
from tai42_mcp_dynamic_postgres.gen.column_values import ValueForm
from tai42_mcp_dynamic_postgres.gen.schema.codegen import sql_type_to_python_type, value_form


class ColumnInfo(NamedTuple):
    """One introspected column."""

    name: str
    # Python annotation string, e.g. ``Optional[int]`` or ``Timestamp``; ``Optional`` where a stored value may be null.
    python_type: str
    # The type without its modifier and, where the type takes one, the collation, as a column is declared:
    # text COLLATE "C".
    declared_as: str
    # The form in which its values are bound; None where they are bound as text.
    form: Optional[ValueForm]
    # Column has a database default (incl. serial/identity), so it is omittable
    # on insert and the default applies when omitted.
    has_default: bool
    # Whether a null may be written.
    nullable: bool
    # What the connected role may do with the column. A column only the database
    # may write (generated, or an ALWAYS identity) is neither insertable nor updatable.
    readable: bool
    insertable: bool
    updatable: bool


@dataclass
class TableInfo:
    """One introspected relation (table, partitioned table, view, or matview) the connected role may use."""

    schema: str
    name: str
    # pg_class.relkind: 'r' ordinary, 'p' partitioned, 'v' view, 'm' matview.
    kind: str
    columns: List[ColumnInfo]
    # Primary-key column names in key order; empty when the relation has no PK or
    # one the role may not read whole.
    primary_key: List[str]
    # Whether the role holds DELETE on the relation.
    may_delete: bool

    @property
    def qualified(self) -> str:
        """The ``schema.name`` identifier of this relation."""
        return f"{self.schema}.{self.name}"

    @property
    def writable(self) -> bool:
        """Whether this relation accepts DML (ordinary or partitioned tables only)."""
        # Ordinary and partitioned tables accept DML; views/matviews are read-only.
        return self.kind in ("r", "p")

    @property
    def readable(self) -> List[ColumnInfo]:
        """Columns a SELECT, and the WHERE of any statement, may name."""
        return [col for col in self.columns if col.readable]

    @property
    def insertable(self) -> List[ColumnInfo]:
        """Columns an INSERT may give a value for."""
        return [col for col in self.columns if self.writable and col.insertable]

    @property
    def updatable(self) -> List[ColumnInfo]:
        """Columns an UPDATE may set."""
        return [col for col in self.columns if self.writable and col.updatable]

    @property
    def deletable(self) -> bool:
        """Whether a DELETE may run."""
        return self.writable and self.may_delete


# A foreign key as (table, [columns], ref_table, [ref_columns]); columns are
# ordered to line up positionally, so composite keys join correctly.
ForeignKey = Tuple[str, List[str], str, List[str]]

# Names are written into the generated source, in its string literals and as the end of its Python names, so one with a
# quote, a space, a semicolon or any other sign never reaches it. No Python name there is a table's or column's alone:
# each has a prefix, so a leading underscore or a Python keyword is safe.
_SAFE_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


# How a table or column gets no tool.
_LEAVE_OUT = (
    "only what the connected role (PG_USER) may use gets a tool, so give it no right on the table, or take back "
    "its rights on the whole table and grant it the other columns by name, as in REVOKE ALL ON app.events FROM agent; "
    "GRANT SELECT (id, name) ON app.events TO agent. A right that comes from ownership, a superuser, another role or "
    "PUBLIC counts too."
)


def _require_safe_identifier(kind: str, name: str, owner: str = "") -> None:
    if not _SAFE_IDENTIFIER.fullmatch(name):
        raise ValueError(
            f"Unsupported {kind} name {name!r}{owner}: tool generation requires names of the letters A to Z, digits "
            f"and underscores that do not start with a digit ([A-Za-z_][A-Za-z0-9_]*). Rename it, or leave it out: "
            f"{_LEAVE_OUT}"
        )


# Ordinary ('r'), partitioned ('p'), view ('v'), and materialized view ('m')
# relations, with the columns the role holds any right on, and all of a table it may delete from.
# Temporary ones are left out, and those an extension made: they are its own, and it may grant them
# to PUBLIC, which only their owner can take back.
# has_default covers explicit DEFAULTs and identity columns, so those columns can
# be omitted on insert. is_enum speaks of the elements where the type is an array.
# A type is named without its modifier, which may stand anywhere in the name: numeric(10,2),
# timestamp(3) with time zone, interval hour to minute. A column of a type that takes no
# collation has none; one of a collatable type names its collation as regcollation spells it.
# never_null speaks of the values a SELECT reads, those of the tables that inherit from
# this one among them: each may hold a null where its own column is not NOT NULL, or
# where the constraint is not validated, which leaves the nulls that stand.
_COLUMN_QUERY = """
    WITH RECURSIVE may_be_null AS (
        SELECT held.attrelid AS relid, held.attname
        FROM pg_attribute held
            LEFT JOIN pg_constraint con ON con.conrelid = held.attrelid AND con.contype = 'n'
                AND con.conkey = ARRAY[held.attnum] AND NOT con.convalidated
        WHERE held.attnum > 0 AND (NOT held.attnotnull OR con.oid IS NOT NULL)
        UNION
        SELECT inhparent, attname FROM may_be_null JOIN pg_inherits ON inhrelid = relid
    )
    SELECT n.nspname AS schema,
           c.relname AS table,
           c.relkind AS kind,
           has_table_privilege(c.oid, 'DELETE') AS may_delete,
           a.attname AS column,
           pg_catalog.format_type(a.atttypid, NULL) AS type,
           NULLIF(a.attcollation, 0)::regcollation::text AS collation,
           COALESCE(element.typtype, t.typtype) = 'e' AS is_enum,
           a.attnotnull AS notnull,
           may_be_null.relid IS NULL AS never_null,
           (a.atthasdef OR a.attidentity <> '') AS has_default,
           has_column_privilege(c.oid, a.attnum, 'SELECT') AS readable,
           own.writable AND has_column_privilege(c.oid, a.attnum, 'INSERT') AS insertable,
           own.writable AND has_column_privilege(c.oid, a.attnum, 'UPDATE') AS updatable
    FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_attribute a ON a.attrelid = c.oid
        JOIN pg_type t ON t.oid = a.atttypid
        LEFT JOIN pg_type element ON element.typarray = t.oid
        LEFT JOIN may_be_null ON may_be_null.relid = c.oid AND may_be_null.attname = a.attname
        CROSS JOIN LATERAL (SELECT a.attgenerated = '' AND a.attidentity <> 'a' AS writable) own
    WHERE c.relkind IN ('r', 'p', 'v', 'm')
      AND c.relpersistence <> 't'
      AND NOT EXISTS (
          SELECT FROM pg_depend d
          WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid
            AND d.refclassid = 'pg_extension'::regclass AND d.deptype = 'e'
      )
      AND a.attnum > 0
      AND NOT a.attisdropped
      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
      AND has_schema_privilege(n.oid, 'USAGE')
      AND (has_column_privilege(c.oid, a.attnum, 'SELECT, INSERT, UPDATE') OR has_table_privilege(c.oid, 'DELETE'))
    ORDER BY n.nspname, c.relname, a.attnum;
"""

# unnest(conkey) WITH ORDINALITY preserves primary-key column order for
# composite keys.
_PK_QUERY = """
    SELECT ns.nspname AS schema,
           cl.relname AS table,
           att.attname AS column
    FROM pg_constraint con
        JOIN pg_class cl ON cl.oid = con.conrelid
        JOIN pg_namespace ns ON ns.oid = cl.relnamespace
        JOIN LATERAL unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord) ON true
        JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = k.attnum
    WHERE con.contype = 'p'
      AND ns.nspname NOT IN ('pg_catalog', 'information_schema')
    ORDER BY ns.nspname, cl.relname, k.ord;
"""

# unnest(conkey, confkey) WITH ORDINALITY keeps composite-key columns aligned
# and ordered, so multi-column foreign keys are reconstructed correctly. The keys
# come by the name of their constraint, whichever table each is of.
_FK_QUERY = """
    SELECT con.conname,
           ns.nspname  AS table_schema,
           cl.relname  AS table_name,
           att.attname AS column_name,
           fns.nspname AS ref_schema,
           fcl.relname AS ref_table,
           fatt.attname AS ref_column
    FROM pg_constraint con
        JOIN pg_class cl ON cl.oid = con.conrelid
        JOIN pg_namespace ns ON ns.oid = cl.relnamespace
        JOIN pg_class fcl ON fcl.oid = con.confrelid
        JOIN pg_namespace fns ON fns.oid = fcl.relnamespace
        JOIN LATERAL unnest(con.conkey, con.confkey) WITH ORDINALITY AS k(att, fatt, ord) ON true
        JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = k.att
        JOIN pg_attribute fatt ON fatt.attrelid = con.confrelid AND fatt.attnum = k.fatt
    WHERE con.contype = 'f'
      AND ns.nspname NOT IN ('pg_catalog', 'information_schema')
    ORDER BY con.conname, ns.nspname, cl.relname, k.ord;
"""


def _assemble_tables(rows: List[Tuple[Any, ...]]) -> Dict[str, TableInfo]:
    """Build the tables, without their primary keys, from the rows of the column query."""
    tables: Dict[str, TableInfo] = {}
    for row in rows:
        schema, table, kind, may_delete, column, col_type, collation, *facts = row
        is_enum, notnull, never_null, has_default, *rights = facts
        _require_safe_identifier("schema", schema)
        _require_safe_identifier("table", table, f" of schema {schema!r}")
        key = f"{schema}.{table}"
        if key not in tables:
            tables[key] = TableInfo(
                schema=schema, name=table, kind=kind, columns=[], primary_key=[], may_delete=may_delete
            )
        if not any(rights):
            continue
        _require_safe_identifier("column", column, f" of table {key!r}")
        try:
            python_type = sql_type_to_python_type(col_type, nullable=not never_null, is_enum=is_enum)
        except ValueError as error:
            raise ValueError(f"Column {column!r} of table {key!r}: {error} To leave it out: {_LEAVE_OUT}") from error
        readable, insertable, updatable = rights
        tables[key].columns.append(
            ColumnInfo(
                name=column,
                python_type=python_type,
                declared_as=f"{col_type} COLLATE {collation}" if collation else col_type,
                form=value_form(col_type, is_enum),
                has_default=has_default,
                nullable=not notnull,
                readable=readable,
                insertable=insertable,
                updatable=updatable,
            )
        )
    return tables


async def introspect_schema() -> Tuple[Dict[str, TableInfo], List[ForeignKey]]:
    """Read what the connected role may use of the live schema and return ``(tables, foreign_keys)``.

    ``tables`` maps ``schema.table`` to its :class:`TableInfo` (columns in
    ordinal order, primary key, and relation kind). A key with a column the role
    may not read is left out: no statement of its could name it.
    """
    async with cursor() as cur:
        await cur.execute(_COLUMN_QUERY)
        tables = _assemble_tables(await cur.fetchall())
        readable = {(key, col.name) for key, info in tables.items() for col in info.readable}

        primary_keys: Dict[str, List[str]] = {}
        await cur.execute(_PK_QUERY)
        for schema, table, column in await cur.fetchall():
            primary_keys.setdefault(f"{schema}.{table}", []).append(column)
        for key, columns in primary_keys.items():
            if all((key, column) in readable for column in columns):
                tables[key].primary_key = columns

        # Constraint names are unique only per table, so group by
        # ``(schema, table, conname)`` — not ``conname`` alone — to keep same-named
        # constraints on different tables separate.
        fk_groups: Dict[Tuple[str, str, str], ForeignKey] = {}
        await cur.execute(_FK_QUERY)
        for conname, schema, table, column, ref_schema, ref_table, ref_column in await cur.fetchall():
            _, cols, _, ref_cols = fk_groups.setdefault(
                (schema, table, conname), (f"{schema}.{table}", [], f"{ref_schema}.{ref_table}", [])
            )
            cols.append(column)
            ref_cols.append(ref_column)

    foreign_keys = [
        (table, cols, ref_table, ref_cols)
        for table, cols, ref_table, ref_cols in fk_groups.values()
        if all((table, col) in readable for col in cols) and all((ref_table, col) in readable for col in ref_cols)
    ]
    return tables, foreign_keys
