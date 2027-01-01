from typing import Any

import pytest
from pydantic import ValidationError

from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValue
from tai42_mcp_dynamic_postgres.gen.filters.builder import (
    build_where_clause,
    resolver_from_columns,
    resolver_from_select_items,
)
from tai42_mcp_dynamic_postgres.gen.filters.models import LogicalFilter, WhereFilter
from tai42_mcp_dynamic_postgres.gen.schema.column_types import Array, Numeric, Real, Timestamp


def render(where_filter, resolver):
    clause, params = build_where_clause(where_filter, resolver)
    return (clause.as_string(None) if clause is not None else None), params


def test_no_where_returns_none(resolver):
    # op is None (no `where` supplied) -> no predicate, no raise.
    sql, params = build_where_clause(None, resolver)
    assert sql is None
    assert params == []


def test_supplied_empty_filter_raises(resolver):
    # A `where` that was supplied but resolves to no predicate must raise rather
    # than silently dropping the WHERE clause and matching every row.
    with pytest.raises(ValueError, match="empty"):
        build_where_clause(WhereFilter.model_validate({}), resolver)
    with pytest.raises(ValueError, match="empty"):
        build_where_clause(WhereFilter.model_validate({"AND": []}), resolver)


@pytest.mark.parametrize(
    "condition",
    [{"eq": None}, {"ne": None, "gt": None}, {}],
)
@pytest.mark.parametrize(
    "around",
    [
        lambda name: {"id": {"eq": 1}, "name": name},
        lambda name: {"AND": [{"id": {"eq": 1}}, {"name": name}]},
        lambda name: {"OR": [{"id": {"eq": 1}}, {"name": name}]},
        lambda name: {"AND": [{"id": {"eq": 1}}], "NOT": {"name": name}},
    ],
)
def test_a_field_with_nothing_to_compare_with_raises(resolver, condition, around):
    # Dropped, the condition would leave the filter matching more rows than it names.
    with pytest.raises(ValueError, match=r"filter on 'name'.*is_null"):
        build_where_clause(WhereFilter.model_validate(around(condition)), resolver)


@pytest.mark.parametrize(
    "where",
    [
        {"AND": [{"id": {"eq": 1}}, {}]},
        {"OR": [{"id": {"eq": 1}}, {}]},
        {"AND": [{"id": {"eq": 1}}], "NOT": {}},
        {"AND": [{"id": {"eq": 1}}], "OR": []},
        {"AND": [{"id": {"eq": 1}}, {"OR": [{"AND": []}]}]},
    ],
)
def test_an_empty_filter_beside_a_real_one_raises(resolver, where):
    with pytest.raises(ValueError, match="empty"):
        build_where_clause(WhereFilter.model_validate(where), resolver)


def test_a_null_beside_a_value_is_an_operator_that_is_not_used(resolver):
    sql, params = render(WhereFilter.model_validate({"id": {"ne": None, "gt": 1}}), resolver)
    assert sql == '"id" > %s'
    assert params == ["1"]
    sql, _ = render(WhereFilter.model_validate({"AND": [{"id": {"gt": 1}}], "OR": None, "NOT": None}), resolver)
    assert sql == '("id" > %s)'


def test_eq_is_parameterized_and_identifier_quoted(resolver):
    sql, params = render(WhereFilter.model_validate({"name": {"eq": "bob"}}), resolver)
    assert sql == '"name" = %s'
    assert params == ["bob"]


@pytest.mark.parametrize(
    ("op", "symbol"),
    [
        ("ne", "!="),
        ("gt", ">"),
        ("gte", ">="),
        ("lt", "<"),
        ("lte", "<="),
        ("like", "LIKE"),
        ("not_like", "NOT LIKE"),
        ("ilike", "ILIKE"),
        ("not_ilike", "NOT ILIKE"),
    ],
)
def test_comparison_operators(resolver, op, symbol):
    sql, params = render(WhereFilter.model_validate({"name": {op: "%x%"}}), resolver)
    assert sql == f'"name" {symbol} %s'
    assert params == ["%x%"]


def test_in_and_not_in(resolver):
    sql, params = render(WhereFilter.model_validate({"id": {"in": [1, 2, 3]}}), resolver)
    assert sql == '"id" IN (%s, %s, %s)'
    assert params == ["1", "2", "3"]

    sql, params = render(WhereFilter.model_validate({"id": {"not_in": [4, 5]}}), resolver)
    assert sql == '"id" NOT IN (%s, %s)'
    assert params == ["4", "5"]


def test_between(resolver):
    sql, params = render(WhereFilter.model_validate({"id": {"between": [1, 10]}}), resolver)
    assert sql == '"id" BETWEEN %s AND %s'
    assert params == ["1", "10"]


@pytest.mark.parametrize("operators", [{"in": [1, None]}, {"not_in": [1, None]}, {"between": [None, 3]}])
def test_a_null_in_the_list_of_a_filter_is_refused_by_the_fields_name(resolver, operators):
    # Bound as NULL, it would leave the list matching no row, or too few.
    with pytest.raises(ValueError, match=r"The filter on 'id' holds a null in its list\. .*is_null"):
        build_where_clause(WhereFilter.model_validate({"id": operators}), resolver)


def test_is_null_true_and_false(resolver):
    sql, _ = render(WhereFilter.model_validate({"name": {"is_null": True}}), resolver)
    assert sql == '"name" IS NULL'
    sql, _ = render(WhereFilter.model_validate({"name": {"is_null": False}}), resolver)
    assert sql == '"name" IS NOT NULL'


def test_and_or_not_nesting(resolver):
    wf = WhereFilter.model_validate({"AND": [{"name": {"eq": "a"}}, {"OR": [{"id": {"gt": 1}}, {"id": {"lt": 0}}]}]})
    sql, params = render(wf, resolver)
    assert sql == '("name" = %s AND ("id" > %s OR "id" < %s))'
    assert params == ["a", "1", "0"]

    sql, params = render(WhereFilter.model_validate({"NOT": {"id": {"eq": 7}}}), resolver)
    assert sql == '(NOT ("id" = %s))'
    assert params == ["7"]


def test_knn_filter(resolver):
    wf = WhereFilter.model_validate(
        {"embedding": {"knn": {"query": [1.0, 2.0], "distance": "cosine", "threshold": 0.5}}}
    )
    sql, params = render(wf, resolver)
    assert sql == '"embedding" <=> (%s)::vector < %s'
    assert params == ["[1.0,2.0]", 0.5]


def test_unknown_field_raises(resolver):
    # The core injection guard: a field name not in the allowlist must raise,
    # never reach the query as raw text.
    with pytest.raises(ValueError, match="Unknown filter field"):
        build_where_clause(WhereFilter.model_validate({"id = 1 OR 1=1 --": {"eq": 1}}), resolver)


def test_injection_payload_as_field_name_raises(resolver):
    with pytest.raises(ValueError, match="Unknown filter field"):
        build_where_clause(WhereFilter.model_validate({"name); DROP TABLE users; --": {"eq": "x"}}), resolver)


def test_unknown_operator_raises():
    # An unknown/typo'd operator must raise, not silently produce an empty filter.
    with pytest.raises(ValidationError):
        WhereFilter.model_validate({"name": {"eqq": "x"}})


def test_empty_in_list_raises():
    with pytest.raises(ValidationError):
        WhereFilter.model_validate({"id": {"in": []}})
    with pytest.raises(ValidationError):
        WhereFilter.model_validate({"id": {"not_in": []}})


def test_between_wrong_arity_raises():
    with pytest.raises(ValidationError):
        WhereFilter.model_validate({"id": {"between": [1]}})
    with pytest.raises(ValidationError):
        WhereFilter.model_validate({"id": {"between": [1, 2, 3]}})


def test_mixed_logical_and_field_rejected():
    # A field filter alongside a logical key must raise rather than silently
    # dropping the field filter.
    with pytest.raises(ValueError, match="Cannot mix logical keys"):
        WhereFilter.model_validate({"name": {"eq": "x"}, "AND": [{"id": {"gt": 1}}]})


def test_pure_logical_filter_still_valid():
    # Multiple logical keys together are fine.
    wf = WhereFilter.model_validate({"AND": [{"id": {"gt": 1}}], "OR": [{"id": {"lt": 0}}]})
    assert isinstance(wf.root, LogicalFilter)


def test_reserved_keys_rejected_by_model():
    # Using a reserved logical key as a direct field name (value shaped as a
    # FilterOp, not a list) must be rejected rather than silently misread.
    with pytest.raises(ValueError, match="reserved keys"):
        WhereFilter.model_validate({"AND": {"eq": 1}})


def test_join_resolver_quotes_qualified_names():
    resolver = resolver_from_select_items(
        [(["public", "users", "name"], "users_name")], {"users_name": ColumnValue(str)}
    )
    sql, params = render(WhereFilter.model_validate({"users_name": {"eq": "z"}}), resolver)
    assert sql == '"public"."users"."name" = %s'
    assert params == ["z"]


@pytest.mark.parametrize(
    ("annotation", "form", "compared", "operators", "bound"),
    [
        (Any, "json", "NULLIF(\"c\"::jsonb, 'null')", {"eq": "1"}, ["1"]),
        (Any, "json", "NULLIF(\"c\"::jsonb, 'null')", {"between": [1, {"k": 2}]}, [1, {"k": 2}]),
        (Any, "json", "NULLIF(\"c\"::jsonb, 'null')", {"in": [{"k": 1}, "x"]}, [{"k": 1}, "x"]),
        (Any, "jsonb", "NULLIF(\"c\", 'null')", {"eq": {"k": 1}}, [{"k": 1}]),
        (list[Any], "json_array", "array_replace(\"c\"::jsonb[], 'null', NULL)", {"ne": ["x"]}, [["x"]]),
    ],
)
def test_a_value_of_a_json_column_is_compared_as_json(annotation, form, compared, operators, bound):
    resolver = resolver_from_columns({"c": ColumnValue(annotation, form)})
    sql, params = render(WhereFilter.model_validate({"c": operators}), resolver)
    assert sql is not None
    assert sql.startswith(f"{compared} ")
    assert [[item.obj for item in p] if isinstance(p, list) else p.obj for p in params] == bound


@pytest.mark.parametrize(
    ("annotation", "form", "asked"),
    [
        (Any, "json", "NULLIF(json_typeof(\"c\"), 'null')"),
        (Any, "jsonb", "NULLIF(\"c\", 'null')"),
        (list[Any], "json_array", '"c"'),
    ],
)
def test_a_json_column_is_null_where_it_is_sql_null_or_holds_a_json_null(annotation, form, asked):
    # A cast to jsonb fails on a value that it cannot hold; one to json writes the whole value out.
    resolver = resolver_from_columns({"c": ColumnValue(annotation, form)})
    for is_null, answer in ((True, "IS NULL"), (False, "IS NOT NULL")):
        assert render(WhereFilter.model_validate({"c": {"is_null": is_null}}), resolver) == (f"{asked} {answer}", [])


@pytest.mark.parametrize(
    ("annotation", "value", "bound"),
    [
        (Numeric, 12.34, "12.34"),
        (Real, 0.1, "0.1"),
        (Timestamp | None, "2024-03-05T10:00:00", "2024-03-05 10:00:00"),
        (Array[int], [1, [2, None]], ["1", ["2", None]]),
    ],
)
def test_every_operator_binds_a_value_as_the_text_of_its_columns_type(annotation, value, bound):
    resolver = resolver_from_columns({"c": ColumnValue(annotation)})
    for operator in ("eq", "ne", "gt", "gte", "lt", "lte"):
        assert render(WhereFilter.model_validate({"c": {operator: value}}), resolver)[1] == [bound]
    for operator in ("in", "not_in", "between"):
        assert render(WhereFilter.model_validate({"c": {operator: [value, value]}}), resolver)[1] == [bound, bound]


@pytest.mark.parametrize(
    ("annotation", "form", "value", "reason"),
    [
        (int, None, 5.5, "5.5, which the column does not take: Input should be a valid integer"),
        (Timestamp, None, "2024-03-05T10:00:00Z", "'2024-03-05T10:00:00Z', .*the column holds no time zone"),
        (Array[Timestamp], None, ["2024-03-05T10:00:00Z"], "'2024-03-05T10:00:00Z', .*the column holds no time zone"),
        (list[float], "vector", "[1,2.5]", "Input should be a valid list"),
        (list[Any], "json_array", "xy", "'xy', .*Input should be a valid list"),
    ],
)
@pytest.mark.parametrize("operators", [lambda value: {"eq": value}, lambda value: {"in": [value]}])
def test_a_value_that_is_not_of_its_columns_type_is_refused_by_the_fields_name(
    annotation, form, value, reason, operators
):
    resolver = resolver_from_columns({"c": ColumnValue(annotation, form)})
    where = WhereFilter.model_validate({"NOT": {"c": operators(value)}})
    with pytest.raises(ValueError, match=f"The filter on 'c' has the value .*{reason}"):
        build_where_clause(where, resolver)


@pytest.mark.parametrize("operator", ["like", "not_like", "ilike", "not_ilike"])
@pytest.mark.parametrize("annotation", [Timestamp, Numeric, int, Array[int]])
def test_a_pattern_for_a_column_that_is_not_text_is_refused_by_its_operator(annotation, operator):
    resolver = resolver_from_columns({"c": ColumnValue(annotation)})
    with pytest.raises(ValueError, match=f"^The filter on 'c' uses {operator!r}, which matches text alone") as caught:
        build_where_clause(WhereFilter.model_validate({"c": {operator: "2024-01%"}}), resolver)
    assert "2024-01%" not in str(caught.value)
