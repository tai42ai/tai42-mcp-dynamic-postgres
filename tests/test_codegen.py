from typing import Any, Optional

import pytest
from pydantic import BaseModel, Field, TypeAdapter

from tai42_mcp_dynamic_postgres.gen.schema.codegen import (
    sql_columns_to_pydantic_model,
    sql_type_to_python_type,
    value_form,
)


@pytest.mark.parametrize(
    ("sql_type", "nullable", "expected"),
    [
        ("integer", False, "Given[int]"),
        ("bigint", False, "Given[int]"),
        ("double precision", False, "Given[Real]"),
        ("boolean", False, "Given[bool]"),
        ("text", True, "Optional[Given[str]]"),
        # Native mappings
        ("uuid", False, "Given[uuid.UUID]"),
        ("uuid", True, "Optional[Given[uuid.UUID]]"),
        ("date", False, "Given[Date]"),
        ("timestamp without time zone", False, "Given[Timestamp]"),
        ("timestamp with time zone", False, "Given[Timestamptz]"),
        ("timestamp with time zone[]", False, "Array[Timestamptz]"),
        ("time without time zone", False, "Given[Time]"),
        ("time with time zone", False, "Given[Timetz]"),
        # numeric, NaN included
        ("numeric", False, "Given[Numeric]"),
        ("numeric", True, "Optional[Given[Numeric]]"),
        # json/jsonb -> Any (scalar json such as 42/"x"/true must validate)
        ("json", False, "Given[Any]"),
        ("jsonb", False, "Given[Any]"),
        ("jsonb", True, "Optional[Given[Any]]"),
        # Vector and arrays
        ("vector", False, "Given[List[Given[float]]]"),
        ("integer[]", False, "Array[int]"),
        ("jsonb[]", False, "List[Any]"),
        ("text[]", True, "Optional[Array[str]]"),
        ("numeric[]", False, "Array[Numeric]"),
    ],
)
def test_sql_type_to_python_type(sql_type, nullable, expected):
    assert sql_type_to_python_type(sql_type, nullable) == expected


def test_enum_column_maps_to_str():
    # A user-defined enum type maps to str rather than aborting generation.
    assert sql_type_to_python_type("mood", False, is_enum=True) == "Given[str]"
    assert sql_type_to_python_type('app."Mood"', True, is_enum=True) == "Optional[Given[str]]"
    assert sql_type_to_python_type('"Mood"[]', False, is_enum=True) == "Array[str]"


def test_unknown_type_raises():
    # Unknown (non-enum) types raise rather than silently widening to Any.
    with pytest.raises(ValueError, match="Unsupported PostgreSQL type"):
        sql_type_to_python_type("some_custom_enum", False)
    with pytest.raises(ValueError, match="Unsupported PostgreSQL type"):
        sql_type_to_python_type("money[]", False)


def test_an_array_of_vectors_raises():
    with pytest.raises(ValueError, match="Unsupported PostgreSQL type"):
        sql_type_to_python_type("vector[]", False)


@pytest.mark.parametrize(
    ("sql_type", "expected"),
    [
        ("json", "json"),
        ("jsonb", "jsonb"),
        ("jsonb[]", "json_array"),
        ("integer", None),
        ("double precision", None),
        ("real", None),
        ("text[]", None),
        ("numeric[]", None),
        ("vector", "vector"),
    ],
)
def test_value_form(sql_type, expected):
    assert value_form(sql_type) == expected


@pytest.mark.parametrize("sql_type", ["vector", "vector[]"])
def test_an_enum_is_bound_as_text_whatever_its_name(sql_type):
    assert value_form(sql_type, is_enum=True) is None


def test_pydantic_model_generation():
    name, code = sql_columns_to_pydantic_model("insert", "public.users", [("id", "int"), ("name", "Optional[str]")])
    assert name == "InsertRow_public_users"
    compile(code, "<model>", "exec")
    assert 'column_id: int = Field(alias="id")' in code
    assert 'column_name: Optional[str] = Field(default=None, alias="name")' in code


def test_a_column_that_may_be_left_out_has_no_default_in_the_schema():
    columns = [("id", "int"), ("n", "int"), ("note", "Optional[str]")]
    name, code = sql_columns_to_pydantic_model("insert", "public.t", columns, omittable={"n", "note"})
    ns: dict = {"BaseModel": BaseModel, "Field": Field, "Optional": Optional}
    exec(compile(code, "<model>", "exec"), ns)
    served = ns[name].model_json_schema()
    assert served["required"] == ["id"]
    assert not [column for column, of in served["properties"].items() if "default" in of]
    assert ns[name](id=1).model_fields_set == {"column_id"}


def test_json_scalar_value_validates_against_any_model():
    # A jsonb column maps to Any, so a scalar json value (42 / "x" / true) as well
    # as a dict/list must validate through the generated model.
    _, code = sql_columns_to_pydantic_model("select", "public.doc", [("meta", "Any")])
    ns: dict = {"BaseModel": BaseModel, "Any": Any, "Field": Field}
    exec(compile(code, "<model>", "exec"), ns)
    model = ns["SelectRow_public_doc"]
    for value in (42, "x", True, {"k": 1}, [1, 2, 3]):
        assert model(meta=value).column_meta == value


@pytest.mark.parametrize("refuse_unknown", [False, True])
def test_a_row_is_given_and_declared_under_its_columns_names(refuse_unknown):
    name, code = sql_columns_to_pydantic_model("select", "public.t", [("id", "int")], refuse_unknown=refuse_unknown)
    ns: dict = {"BaseModel": BaseModel, "Field": Field}
    exec(compile(f"{code}\nRows = list[{name}]", "<model>", "exec"), ns)
    rows = TypeAdapter(ns["Rows"])
    # No `by_alias` is given: the model alone decides, whatever serialises it.
    assert rows.dump_python(rows.validate_python([{"id": 1}])) == [{"id": 1}]
    assert rows.dump_json(rows.validate_python([{"id": 1}])) == b'[{"id":1}]'
    assert list(rows.json_schema(mode="serialization")["$defs"][name]["properties"]) == ["id"]


def test_a_model_with_no_columns_is_valid_python():
    _, code = sql_columns_to_pydantic_model("insert", "public.empty", [])
    compile(code, "<model>", "exec")


def test_tables_whose_tools_differ_in_name_never_share_a_model():
    tables = ["public.log1", "public.log_1", "public.Log1", "public.l.og1"]
    assert len({sql_columns_to_pydantic_model("select", name, [])[0] for name in tables}) == len(tables)
