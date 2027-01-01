"""Unit tests for the types of the generated row models: what they take, and what they give as JSON."""

import datetime
import re
import uuid
from decimal import Decimal

import pytest
from pydantic import TypeAdapter, ValidationError

from tai42_mcp_dynamic_postgres.gen.schema.column_types import (
    Array,
    Date,
    Given,
    Numeric,
    Real,
    Time,
    Timestamp,
    Timestamptz,
    Timetz,
)


@pytest.mark.parametrize(
    ("column_type", "given", "taken"),
    [
        (Date, "2024-01-02", datetime.date(2024, 1, 2)),
        (Date, "infinity", "infinity"),
        (Date, "10000-01-01", "10000-01-01"),
        (Timestamp, "2024-01-02T03:04:05", datetime.datetime(2024, 1, 2, 3, 4, 5)),
        (Timestamp, "0044-03-15 12:30:00.5 BC", "0044-03-15 12:30:00.5 BC"),
        (Timestamptz, "0044-03-15 12:30:00.5+00:53:28 BC", "0044-03-15 12:30:00.5+00:53:28 BC"),
        (Timestamptz, "1935-06-01 11:15:30.250000-00:44:30", "1935-06-01 11:15:30.250000-00:44:30"),
        (Time, "03:04:05", datetime.time(3, 4, 5)),
        (Time, "24:00:00", "24:00:00"),
        (Timetz, "24:00:00+02", "24:00:00+02"),
        (Timetz, "12:00:00+00:44:30", "12:00:00+00:44:30"),
    ],
)
def test_a_date_or_time_is_pythons_own_or_the_text_of_one_it_or_json_cannot_hold(column_type, given, taken):
    assert TypeAdapter(column_type).validate_python(given) == taken


@pytest.mark.parametrize(
    ("column_type", "given"),
    [
        (Date, "10000-01-01 03:04:05"),
        (Date, "now"),
        (Timestamp, "infinity BC"),
        (Time, "infinity"),
        (Time, "25:00:00"),
        # A column without a time zone would drop the offset.
        (Timestamp, "10000-01-01 03:04:05+02"),
        (Timestamp, "1935-06-01 11:15:30-00:44:30"),
        (Time, "24:00:00+02"),
        (Time, "12:00:00+00:44:30"),
    ],
)
def test_text_that_is_no_value_of_the_column_is_refused(column_type, given):
    with pytest.raises(ValidationError):
        TypeAdapter(column_type).validate_python(given)


@pytest.mark.parametrize("offset", ["Z", "+05:00"])
@pytest.mark.parametrize(
    ("column_type", "value"),
    [
        (Timestamp, "2024-03-05T10:00:00"),
        (Time, "03:04:05"),
        (Array[Timestamp], ["2024-03-05T10:00:00"]),
        (Array[Time], ["03:04:05"]),
    ],
)
def test_a_column_without_a_time_zone_refuses_an_offset_in_words(column_type, value, offset):
    zoned = [value[0] + offset] if isinstance(value, list) else value + offset
    TypeAdapter(column_type).validate_python(value)
    with pytest.raises(ValidationError, match="the column holds no time zone; give the value without an offset"):
        TypeAdapter(column_type).validate_python(zoned)


@pytest.mark.parametrize("given", [1704067200, 1704067200.5, "20240101", "2024", "1704067200", "1.5e3"])
@pytest.mark.parametrize("column_type", [Date, Timestamp, Timestamptz, Time, Timetz])
def test_a_date_or_time_refuses_a_number_in_words(column_type, given):
    for type_, value in ((column_type, given), (Array[column_type], [given])):
        with pytest.raises(ValidationError, match="a number is no date or time; give the value as select returns it"):
            TypeAdapter(type_).validate_python(value)


@pytest.mark.parametrize(
    ("of_column", "of_array", "given"),
    [
        (Given[Timestamp], Array[Timestamp], "2024-01-02T03:04:05.1234567"),
        (Given[Numeric], Array[Numeric], "1.50"),
        (Given[int], Array[int], "1_000"),
        (Given[int], Array[int], True),
        (Given[Real], Array[Real], 1),
        (Given[Numeric], Array[Numeric], 1.5),
    ],
)
def test_a_value_of_json_is_kept_as_given_once_the_type_takes_it(of_column, of_array, given):
    kept = TypeAdapter(of_column).validate_python(given)
    assert (type(kept), kept) == (type(given), given)
    assert TypeAdapter(of_array).validate_python([given, [given], None]) == [given, [given], None]


def test_an_array_takes_the_six_dimensions_postgresql_holds_and_no_seventh():
    six_deep = [[[[[[1, None]]]]]]
    assert TypeAdapter(Array[int]).validate_python(six_deep) == six_deep
    with pytest.raises(ValidationError, match="Input should be a valid integer"):
        TypeAdapter(Array[int]).validate_python([six_deep])


@pytest.mark.parametrize(
    ("column_type", "given", "places"),
    [
        (Array[int], [1, "x"], [(1, "item"), (1, "array")]),
        (Array[int], [[1], [2, "x"]], [(1, "item"), (1, "array", 1, "item"), (1, "array", 1, "array")]),
        (Date, "soon", [("value",), ("text",)]),
    ],
)
def test_the_place_of_a_refusal_names_the_item_and_the_level_by_a_word(column_type, given, places):
    with pytest.raises(ValidationError) as refusal:
        TypeAdapter(column_type).validate_python(given)
    assert [error["loc"] for error in refusal.value.errors()] == places


@pytest.mark.parametrize(
    ("column_type", "value"),
    [
        (Given[Timestamp], datetime.datetime(2024, 1, 2, 3, 4, 5, 123457)),
        (Given[Numeric], Decimal("1.50")),
        (Given[uuid.UUID], uuid.UUID(int=1)),
        (Given[list[float]], [1.0, 2.5]),
    ],
)
def test_what_is_no_scalar_of_json_is_typed(column_type, value):
    assert TypeAdapter(column_type).validate_python(value) == value


@pytest.mark.parametrize(
    ("column_type", "value"),
    [(Given[int], 5.5), (Given[int], {}), (Given[Date], "soon"), (Given[Time], "03:04:05Z")],
)
def test_what_the_type_refuses_is_not_kept(column_type, value):
    with pytest.raises(ValidationError):
        TypeAdapter(column_type).validate_python(value)


@pytest.mark.parametrize(
    "given", ["NaN", "Infinity", "-Infinity", "inf", "0", "-0.0", "0e5", "0e400", "1.5", "1e308", "5e-324"]
)
def test_a_float_takes_the_text_of_every_value_it_holds(given):
    assert str(TypeAdapter(Real).validate_python(given)) == str(float(given))


def test_the_input_schema_of_a_number_says_every_value_it_takes():
    real, numeric = (TypeAdapter(column_type).json_schema() for column_type in (Real, Numeric))
    assert real["anyOf"] == [{"type": "number"}, {"type": "string", "enum": ["NaN", "Infinity", "-Infinity"]}]
    for name in real["anyOf"][1]["enum"]:
        assert str(TypeAdapter(Real).validate_python(name)) == str(float(name))
    assert [option["type"] for option in numeric["anyOf"]] == ["number", "string"]
    assert "more than 15 significant digits as a string" in numeric["description"]


def test_a_number_json_has_none_for_is_given_by_its_name():
    numbers = [1.5, float("nan"), float("inf"), float("-inf")]
    assert TypeAdapter(list[Real]).dump_json(numbers) == b'[1.5,"NaN","Infinity","-Infinity"]'


@pytest.mark.parametrize(
    ("column_type", "value"),
    [
        (Timestamp, "2024-01-02T03:04:05"),
        (Timestamp, "2024-01-02T03:04:05.123456"),
        (Timestamp, "infinity"),
        (Time, "03:04:05"),
        (Time, "03:04:05.123456"),
        (Time, "24:00:00"),
    ],
)
@pytest.mark.parametrize("mode", ["validation", "serialization"])
def test_the_schema_of_a_column_without_a_time_zone_is_what_it_takes_and_gives(column_type, value, mode):
    # The formats of JSON Schema for a time ask for an offset, which the column refuses.
    options = TypeAdapter(column_type).json_schema(mode=mode)["anyOf"]
    assert [set(option) for option in options] == [{"type", "pattern"}] * 2

    def told(text):
        return any(re.search(option["pattern"], text) for option in options)

    adapter = TypeAdapter(column_type)
    assert told(adapter.dump_python(adapter.validate_python(value), mode="json"))
    assert told(value)
    assert not told(value + "Z")
    assert not told(value + "+05:00")
