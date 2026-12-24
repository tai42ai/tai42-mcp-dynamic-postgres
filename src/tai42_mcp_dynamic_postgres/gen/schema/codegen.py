"""Map PostgreSQL types to Python annotations and build Pydantic row models."""

from typing import Collection, FrozenSet, List, Optional, Tuple

from tai42_mcp_dynamic_postgres.gen.column_values import ValueForm

# PostgreSQL scalar type, by the name ``pg_catalog.format_type`` gives it without a modifier -> Python
# annotation ``T``, the type psycopg returns on a pooled connection. A column's is ``Given[T]``, that of an
# array ``Array[T]``, and that of an array of ``json`` or ``jsonb`` ``List[Any]``.
SQL_TO_PYTHON = {
    # Integer types
    "smallint": "int",
    "integer": "int",
    "bigint": "int",
    # Floating point
    "real": "Real",
    "double precision": "Real",
    # Exact numeric -> decimal.Decimal
    "numeric": "Numeric",
    # Boolean
    "boolean": "bool",
    # Character types
    "text": "str",
    "character varying": "str",
    "character": "str",
    "uuid": "uuid.UUID",
    # Temporal types -> native datetime objects, and text for a value they cannot hold
    "date": "Date",
    "timestamp without time zone": "Timestamp",
    "timestamp with time zone": "Timestamptz",
    "time without time zone": "Time",
    "time with time zone": "Timetz",
    # JSON types -> Any (a scalar json value such as 42, "x", or true must validate)
    "json": "Any",
    "jsonb": "Any",
    # Carried as the text PostgreSQL writes and reads
    "bytea": "str",
    "inet": "str",
    "cidr": "str",
    "macaddr": "str",
    "interval": "str",
    # Vector (pgvector)  # noqa: ERA001 - section label for the pgvector entry, not commented-out code
    "vector": "List[Given[float]]",
}

# psycopg reads and writes a vector, and no array of them.
_NO_ARRAY: FrozenSet[str] = frozenset({"vector"})

_JSON_TYPES: FrozenSet[str] = frozenset({"json", "jsonb"})

# What opens the annotation of a column that may hold a null; a bracket closes it.
_OPTIONAL = "Optional["


def _split_array(sql_type: str) -> Tuple[str, bool]:
    """Return the type, or the element type of an array, in lower case, and whether it is an array."""
    sql_type = sql_type.lower().strip()
    return sql_type.removesuffix("[]"), sql_type.endswith("[]")


def optional(annotation: str) -> str:
    """Return ``annotation`` as that of a column that may hold a null."""
    return f"{_OPTIONAL}{annotation}]"


def may_hold_null(annotation: str) -> bool:
    """Whether a column read as ``annotation`` may hold a null."""
    return annotation.startswith(_OPTIONAL)


def strip_optional(annotation: str) -> str:
    """Return ``annotation`` without the ``Optional`` around it."""
    if may_hold_null(annotation):
        return annotation[len(_OPTIONAL) : -1]
    return annotation


def sql_type_to_python_type(sql_type: str, nullable: bool, is_enum: bool = False) -> str:
    """Map a type, as ``pg_catalog.format_type`` names it without a modifier, to a Python annotation.

    ``is_enum`` tells that the type, or the element type of an array, is a
    user-defined enum: it maps to ``str`` whatever its name. Any other unknown
    type raises rather than silently widening to ``Any``.
    """
    scalar, is_array = _split_array(sql_type)
    if not is_enum and (scalar not in SQL_TO_PYTHON or (is_array and scalar in _NO_ARRAY)):
        raise ValueError(f"Unsupported PostgreSQL type {sql_type!r}: no Python mapping.")
    py_type = "str" if is_enum else SQL_TO_PYTHON[scalar]
    if not is_array:
        py_type = f"Given[{py_type}]"
    elif scalar in _JSON_TYPES:
        # A json element may itself be null or a list.
        py_type = "List[Any]"
    else:
        py_type = f"Array[{py_type}]"
    return optional(py_type) if nullable else py_type


def value_form(sql_type: str, is_enum: bool = False) -> Optional[ValueForm]:
    """Return the form in which a value of the type is bound, or None where it is bound as text.

    ``is_enum`` tells what it tells ``sql_type_to_python_type``: an enum is bound as text whatever its name.
    """
    if is_enum:
        return None
    scalar, is_array = _split_array(sql_type)
    if scalar in _JSON_TYPES and is_array:
        return "json_array"
    if scalar == "json" or scalar == "jsonb":
        return scalar
    return "vector" if scalar == "vector" else None


def field_name(column: str) -> str:
    """Name of the model field that carries ``column``; the column's own name is the field's alias.

    The prefix keeps a column from taking the name of a type an annotation uses,
    or of a member every pydantic model has.
    """
    return f"column_{column}"


def sql_columns_to_pydantic_model(
    prefix: str,
    table: str,
    columns: List[Tuple[str, str]],
    refuse_unknown: bool = False,
    omittable: Collection[str] = (),
) -> Tuple[str, str]:
    """Return the model class name and its generated source for the given columns.

    ``table`` is unchanged in the class name but for its dots, so two tables whose
    tools differ in name never share a model. Optional-typed columns default to
    ``None``. A row is given under the names of its columns, whatever serialises it.
    With ``refuse_unknown`` a value for any other name is an error. A column of
    ``omittable`` may be left out whatever its type, and the schema names no default
    for it: a null given is not the same as no value.
    """
    operation = "".join(word.capitalize() for word in prefix.split("_"))
    model_name = f"{operation}Row_{table.replace('.', '_')}"

    def format_field(col: str, typ: str) -> str:
        if col in omittable:
            default = "default_factory=lambda: None, "
        else:
            default = "default=None, " if may_hold_null(typ) else ""
        return f'    {field_name(col)}: {typ} = Field({default}alias="{col}")'

    config = '"serialize_by_alias": True' + (', "extra": "forbid"' if refuse_unknown else "")
    body = [f"    model_config = {{{config}}}", *(format_field(col, typ) for col, typ in columns)]
    return model_name, "\n".join([f"\nclass {model_name}(BaseModel):", *body, ""])
