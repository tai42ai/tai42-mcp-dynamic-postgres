from typing import Any

import pytest

from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValue
from tai42_mcp_dynamic_postgres.gen.filters.builder import resolver_from_columns
from tai42_mcp_dynamic_postgres.gen.order.builder import build_order_by_clause
from tai42_mcp_dynamic_postgres.gen.order.models import OrderByItem


def ordered(order_by, resolver):
    """Return the text of the clause for ``order_by``, and its parameters."""
    clause, params = build_order_by_clause(order_by, resolver)
    assert clause is not None
    return clause.as_string(None), params


def test_empty_order_returns_none(resolver):
    sql, params = build_order_by_clause(None, resolver)
    assert sql is None
    assert params == []


def test_single_and_multi_order(resolver):
    sql, params = ordered([OrderByItem(field="name", direction="DESC")], resolver)
    assert sql == 'ORDER BY "name" DESC'
    assert params == []

    sql, _ = ordered(
        [OrderByItem(field="name", direction="ASC"), OrderByItem(field="id", direction="DESC")],
        resolver,
    )
    assert sql == 'ORDER BY "name" ASC, "id" DESC'


def test_knn_order(resolver):
    item = OrderByItem.model_validate(
        {"field": "embedding", "knn": {"query": [1.0, 2.0], "distance": "l2", "direction": "DESC"}}
    )
    sql, params = ordered([item], resolver)
    assert sql == 'ORDER BY "embedding" <-> (%s)::vector DESC'
    assert params == ["[1.0,2.0]"]


def test_unknown_order_field_raises(resolver):
    with pytest.raises(ValueError, match="Unknown order_by field"):
        build_order_by_clause([OrderByItem(field="id; DROP TABLE x", direction="ASC")], resolver)


def test_nulls_first_and_last(resolver):
    sql, _ = ordered([OrderByItem(field="name", direction="ASC", nulls="FIRST")], resolver)
    assert sql == 'ORDER BY "name" ASC NULLS FIRST'

    sql, _ = ordered([OrderByItem(field="id", direction="DESC", nulls="LAST")], resolver)
    assert sql == 'ORDER BY "id" DESC NULLS LAST'


def test_nulls_unset_uses_postgres_default(resolver):
    # Without nulls set, no NULLS clause is emitted (Postgres default applies).
    sql, _ = ordered([OrderByItem(field="name", direction="ASC")], resolver)
    assert "NULLS" not in sql


def test_nulls_on_knn_order(resolver):
    item = OrderByItem.model_validate(
        {
            "field": "embedding",
            "nulls": "LAST",
            "knn": {"query": [1.0, 2.0], "distance": "l2", "direction": "DESC"},
        }
    )
    sql, params = ordered([item], resolver)
    assert sql == 'ORDER BY "embedding" <-> (%s)::vector DESC NULLS LAST'
    assert params == ["[1.0,2.0]"]


@pytest.mark.parametrize(
    ("on_item", "in_knn", "used"),
    [({"direction": "DESC"}, {}, "DESC"), ({}, {"direction": "DESC"}, "DESC"), ({}, {}, "ASC")]
    + [({"direction": way}, {"direction": way}, way) for way in ("ASC", "DESC")],
)
def test_the_direction_of_a_knn_item_counts_wherever_it_is_given(resolver, on_item, in_knn, used):
    item = OrderByItem.model_validate({"field": "embedding", "knn": {"query": [1.0], **in_knn}, **on_item})
    sql, _ = ordered([item], resolver)
    assert sql == f'ORDER BY "embedding" <-> (%s)::vector {used}'


@pytest.mark.parametrize(
    ("form", "compared"),
    [
        ("json", "NULLIF(\"c\"::jsonb, 'null')"),
        ("jsonb", "NULLIF(\"c\", 'null')"),
        ("json_array", "array_replace(\"c\"::jsonb[], 'null', NULL)"),
    ],
)
def test_a_json_column_is_ordered_by_what_the_filters_compare(form, compared):
    resolver = resolver_from_columns({"c": ColumnValue(Any, form)})
    sql, _ = ordered([OrderByItem(field="c")], resolver)
    assert sql == f"ORDER BY {compared} ASC"


def test_two_directions_that_differ_raise(resolver):
    item = OrderByItem.model_validate(
        {"field": "embedding", "direction": "DESC", "knn": {"query": [1.0], "direction": "ASC"}}
    )
    with pytest.raises(ValueError, match="two directions"):
        build_order_by_clause([item], resolver)
