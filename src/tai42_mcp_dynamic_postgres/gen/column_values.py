"""A column's value: checked as the column's type on every verb, then bound so that PostgreSQL reads it as that type."""

from functools import cache
from typing import Any, Dict, List, Literal, Mapping, Optional, Type, Union, cast

from psycopg.types.json import Json, Jsonb
from pydantic import BaseModel, TypeAdapter

from tai42_mcp_dynamic_postgres.gen.vector import vector_literal

# What PostgreSQL does not read from the text of the Python value: a JSON value goes as JSON, a vector as its literal.
ValueForm = Literal["json", "jsonb", "json_array", "vector"]


def _json_text(value: Any) -> Any:
    """Return the text of ``value`` as JSON writes it, or of each item of a list. A null in a list stays one."""
    if isinstance(value, list):
        return [_json_text(item) for item in cast("List[Any]", value)]
    if isinstance(value, bool):
        return "true" if value else "false"
    return None if value is None else str(value)


def given_values(row: BaseModel) -> Dict[str, Any]:
    """Return the values the caller gave for ``row``, a null too, by the name of their column."""
    given = row.model_fields_set
    return {field.alias or name: getattr(row, name) for name, field in type(row).model_fields.items() if name in given}


@cache
def _adapter(annotation: Any) -> TypeAdapter[Any]:
    """Return what validates a value of ``annotation``, one for all the columns of the type: to build it is slow."""
    return TypeAdapter(annotation)


class ColumnValue:
    """The Python type of a column's value and the form it is bound in; text where no ``form`` is given."""

    def __init__(self, annotation: Any, form: Optional[ValueForm] = None) -> None:
        """Take the type a row model declares for the column."""
        self.form = form
        self._type = _adapter(annotation)

    def bind(self, value: Any, json_wrapper: Type[Union[Json, Jsonb]] = Json) -> Any:
        """Return ``value`` as it is bound, a JSON one as ``json_wrapper``; one that is not of the type raises.

        ``None`` stays SQL ``NULL``; it is never the JSON value ``null``.
        """
        if value is None:
            return None
        typed = self._type.validate_python(value)
        if self.form in ("json", "jsonb"):
            return json_wrapper(typed)
        if self.form == "json_array":
            return [None if item is None else json_wrapper(item) for item in typed]
        if self.form == "vector":
            return vector_literal(_json_text(typed))
        # Sent without a type, the text is read as the column's own, by PostgreSQL alone. A number or a time sent as
        # such has a type of its own, by which PostgreSQL would convert the column, or the value, before it compares
        # or stores.
        return _json_text(typed)


# The columns a statement may name, by the name the caller gives.
ColumnValues = Mapping[str, ColumnValue]
