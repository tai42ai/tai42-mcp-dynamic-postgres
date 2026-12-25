"""Unit tests for a column's value: how it is bound for each type and form."""

import datetime
import uuid
from decimal import Decimal
from typing import Any, List, Optional

import pytest
from psycopg.types.json import Json, Jsonb
from pydantic import ValidationError

from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValue
from tai42_mcp_dynamic_postgres.gen.schema.column_types import Array, Date, Given, Numeric, Real, Timestamp, Timestamptz


@pytest.mark.parametrize(
    ("annotation", "value", "bound"),
    [
        (Given[int], 5, "5"),
        (Given[bool], True, "true"),
        (Given[str], "a", "a"),
        (Optional[Given[str]], "", ""),
        (Given[uuid.UUID], uuid.UUID(int=1), "00000000-0000-0000-0000-000000000001"),
        (Given[Real], 0.1, "0.1"),
        (Given[Real], "-Infinity", "-Infinity"),
        (Given[Numeric], 1234567890123.4567, "1234567890123.4568"),
        (Given[Numeric], "1234567890123.4567", "1234567890123.4567"),
        (Given[Numeric], Decimal("NaN"), "NaN"),
        (Given[Date], "infinity", "infinity"),
        (Given[Date], datetime.date(24, 1, 2), "0024-01-02"),
        (Given[Timestamp], "2024-03-05T10:00:00", "2024-03-05T10:00:00"),
        (Given[Timestamptz], "2024-03-05T10:00:00.1234567+05:00", "2024-03-05T10:00:00.1234567+05:00"),
        (Array[str], ["a", None, "NULL"], ["a", None, "NULL"]),
        (Array[bool], [False, [True], None], ["false", ["true"], None]),
        (Array[Numeric], [1.5, ["NaN"], None], ["1.5", ["NaN"], None]),
        (Array[int], [], []),
    ],
)
def test_a_value_is_bound_as_the_text_given(annotation, value, bound):
    assert ColumnValue(annotation).bind(value) == bound


def test_a_vector_is_bound_as_its_literal():
    assert ColumnValue(Given[List[Given[float]]], "vector").bind([1, 2.5, "1e-400", True]) == "[1,2.5,1e-400,true]"


@pytest.mark.parametrize("wrapper", [Json, Jsonb])
@pytest.mark.parametrize("value", [{"k": [1, None]}, "1", 0, False, []])
@pytest.mark.parametrize("form", ["json", "jsonb"])
def test_a_json_value_is_bound_as_json(wrapper, value, form):
    bound = ColumnValue(Any, form).bind(value, wrapper)
    (item, null) = ColumnValue(List[Any], "json_array").bind([value, None], wrapper)
    assert (type(bound), bound.obj) == (type(item), item.obj) == (wrapper, value)
    assert null is None


@pytest.mark.parametrize(
    ("annotation", "form"),
    [(int, None), (Any, "json"), (Any, "jsonb"), (List[Any], "json_array"), (List[float], "vector")],
)
def test_none_is_sql_null_in_every_form(annotation, form):
    assert ColumnValue(annotation, form).bind(None) is None


@pytest.mark.parametrize(
    ("annotation", "form", "value"),
    [(int, None, 5.5), (Date, None, "2024-13-45"), (List[float], "vector", "[1]"), (List[Any], "json_array", "xy")],
)
def test_a_value_that_is_not_of_the_columns_type_raises(annotation, form, value):
    with pytest.raises(ValidationError):
        ColumnValue(annotation, form).bind(value)
