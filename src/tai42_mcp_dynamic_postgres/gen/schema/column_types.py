"""The types of generated row models that Python has no name for: what psycopg returns, in a form JSON can carry."""

import datetime
import math
from decimal import Decimal
from typing import Annotated, Any, List, TypeVar, Union

from pydantic import (
    AfterValidator,
    BeforeValidator,
    Field,
    PlainSerializer,
    Tag,
    ValidatorFunctionWrapHandler,
    WithJsonSchema,
    WrapValidator,
)


def _given(value: Any, as_type: ValidatorFunctionWrapHandler) -> Any:
    """Return a string, number or boolean as given once it is of the type, and any other value typed."""
    typed = as_type(value)
    return value if isinstance(value, (str, int, float)) else typed


# A column's value: checked as the type, and bound as given, since Python and PostgreSQL may read one text differently.
_ColumnType = TypeVar("_ColumnType")
Given = Annotated[_ColumnType, WrapValidator(_given)]


def _finite_or_name(value: float) -> Union[float, str]:
    """Return ``value``, or PostgreSQL's name for one JSON has no number for."""
    return value if math.isfinite(value) else str(Decimal(value))


# Both may hold NaN and the infinities. A number of JSON is read as a double, so a numeric is exact only as text.
type Numeric = Annotated[
    Decimal,
    Field(
        allow_inf_nan=True,
        description="Exact as a string. Give a number of more than 15 significant digits as a string.",
    ),
]
type Real = Annotated[
    float,
    PlainSerializer(_finite_or_name, when_used="json"),
    WithJsonSchema(
        {"anyOf": [{"type": "number"}, {"type": "string", "enum": ["NaN", "Infinity", "-Infinity"]}]},
        mode="validation",
    ),
]


# A date or time column may hold values Python has none for: the infinities, a year before 1 or after 9999, and the
# time 24:00:00. One with a time zone may hold a value JSON has none for: an offset with seconds. They are text, in
# PostgreSQL's form. Any other text is refused here, since PostgreSQL would drop the part that the column does not hold.
_CLOCK = r"\d\d:\d\d:\d\d(\.\d+)?"
_OFFSET = r"([+-]\d\d(:\d\d){0,2})?"
_LONG_OFFSET_CLOCK = rf"{_CLOCK}[+-]\d\d:\d\d:\d\d"


def _far(clock: str) -> str:
    """Return the pattern of the dates Python cannot hold, each followed by what ``clock`` matches."""
    return rf"-?infinity|\d{{5,}}-\d\d-\d\d{clock}|\d{{4,}}-\d\d-\d\d{clock} BC"


def _not_a_number(value: Any) -> Any:
    """Refuse a number and the text of one: pydantic reads seconds since 1970 or midnight, PostgreSQL does not."""
    if isinstance(value, str):
        try:
            float(value)
        except ValueError:
            return value
    elif isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    raise ValueError("a number is no date or time; give the value as select returns it")


def _without_zone[T: (datetime.datetime, datetime.time)](value: T) -> T:
    """Refuse an offset: the column holds none, and PostgreSQL would drop it in silence."""
    if value.utcoffset() is not None:
        raise ValueError("the column holds no time zone; give the value without an offset")
    return value


type _OrText[T, Text] = Annotated[
    Union[Annotated[T, BeforeValidator(_not_a_number), Tag("value")], Annotated[Text, Tag("text")]],
    Field(union_mode="left_to_right"),
]
type Date = _OrText[datetime.date, Annotated[str, Field(pattern=rf"^({_far('')})$")]]
# The formats of JSON Schema for a time ask for an offset, so a type without one tells its pattern.
type Timestamp = _OrText[
    Annotated[
        datetime.datetime,
        AfterValidator(_without_zone),
        WithJsonSchema({"type": "string", "pattern": rf"^\d{{4}}-\d\d-\d\d[T ]{_CLOCK}$"}),
    ],
    Annotated[str, Field(pattern=rf"^({_far(f'( {_CLOCK})?')})$")],
]
type Timestamptz = _OrText[
    datetime.datetime,
    Annotated[str, Field(pattern=rf"^({_far(f'( {_CLOCK}{_OFFSET})?')}|\d{{4}}-\d\d-\d\d {_LONG_OFFSET_CLOCK})$")],
]
type Time = _OrText[
    Annotated[
        datetime.time,
        AfterValidator(_without_zone),
        WithJsonSchema({"type": "string", "pattern": rf"^{_CLOCK}$"}),
    ],
    Annotated[str, Field(pattern="^24:00:00$")],
]
type Timetz = _OrText[datetime.time, Annotated[str, Field(pattern=rf"^(24:00:00{_OFFSET}|{_LONG_OFFSET_CLOCK})$")]]

# PostgreSQL declares neither the dimensions of an array, at most six, nor that its elements are filled. No level refers
# to itself: a schema whose definitions hold a cycle is served with every reference in it, and a client follows one for
# every value it checks. An error names a member of a union by its tag, else by the display of its whole type.
_Item = Annotated[Given[_ColumnType], Tag("item")]
_Array1 = List[Union[_Item[_ColumnType], None]]
_Array2 = List[Union[_Item[_ColumnType], Annotated[_Array1[_ColumnType], Tag("array")], None]]
_Array3 = List[Union[_Item[_ColumnType], Annotated[_Array2[_ColumnType], Tag("array")], None]]
_Array4 = List[Union[_Item[_ColumnType], Annotated[_Array3[_ColumnType], Tag("array")], None]]
_Array5 = List[Union[_Item[_ColumnType], Annotated[_Array4[_ColumnType], Tag("array")], None]]
Array = List[Union[_Item[_ColumnType], Annotated[_Array5[_ColumnType], Tag("array")], None]]
