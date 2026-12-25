"""Unit tests for SQL composition and bound-param lists in the DML templates.

Execution is stubbed (fake pool/cursor), so these run without a database and
assert the exact SQL and the exact ordered parameter list.
"""

from typing import Any, Optional

import pytest
from psycopg.types.json import Json
from pydantic import BaseModel, Field

from given_row import given_row
from row_arguments import row_arguments
from tai42_mcp_dynamic_postgres.database import connection
from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValue
from tai42_mcp_dynamic_postgres.gen.filters.models import WhereFilter
from tai42_mcp_dynamic_postgres.gen.order.models import OrderByItem

ID = {"id": ColumnValue(Optional[int])}
NAME = {"name": ColumnValue(Optional[str])}
QTY = {"qty": ColumnValue(Optional[int])}
ITEMS = ID | NAME | QTY


class ItemKey(BaseModel):
    model_config = {"serialize_by_alias": True}
    column_id: int = Field(alias="id")


class LinkKey(BaseModel):
    model_config = {"serialize_by_alias": True}
    column_a: int = Field(alias="a")
    column_b: int = Field(alias="b")


class FakeCursor:
    def __init__(self, cap, rows, rowcount):
        self._cap = cap
        self._rows = rows
        self.rowcount = rowcount

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, query, params=None):
        self._cap["query"] = query
        self._cap["params"] = params

    async def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def cursor(self, *args, **kwargs):
        return self._cursor

    async def set_autocommit(self, value):
        pass


class FakePool:
    def __init__(self, conn):
        self._conn = conn

    def connection(self):
        return self._conn

    async def getconn(self):
        return self._conn

    async def putconn(self, conn):
        pass


@pytest.fixture
def capture(monkeypatch):
    def install(rows=None, rowcount=0):
        cap: dict = {"query": None, "params": None}
        pool = FakePool(FakeConn(FakeCursor(cap, rows or [], rowcount)))
        monkeypatch.setattr(connection, "_pool", pool)
        return cap

    return install


def rendered(cap):
    return cap["query"].as_string(None)


# --- insert -----------------------------------------------------------------


async def test_insert_exact_sql_and_params(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

    cap = capture(rows=[(1,), (2,)])
    rows = [given_row(NAME | QTY, name="a", qty=1), given_row(NAME | QTY, name="b", qty=2)]
    result = await insert_tmpl("public.items", NAME | QTY, rows, key=ItemKey)
    assert rendered(cap) == ('INSERT INTO "public"."items" ("name", "qty") VALUES (%s, %s), (%s, %s)  RETURNING "id"')
    assert cap["params"] == ["a", "1", "b", "2"]
    assert [key.column_id for key in result] == [1, 2]


async def test_insert_writes_default_for_a_column_not_given_and_null_for_a_null_given(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

    cap = capture(rows=[(5,), (6,)])
    rows = [given_row(ID | NAME, name="a"), given_row(ID | NAME, id=None, name="b")]
    await insert_tmpl("public.t", ID | NAME, rows, key=ItemKey)
    assert "VALUES (DEFAULT, %s), (%s, %s)" in rendered(cap)
    assert cap["params"] == ["a", None, "b"]


async def test_insert_binds_each_value_to_its_column_whatever_the_order_of_the_row(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

    cap = capture(rows=[(1,)])
    await insert_tmpl("public.items", NAME | QTY, [given_row(NAME | QTY, qty=1, name="a")], key=ItemKey)
    assert cap["params"] == ["a", "1"]


async def test_insert_json_column_wrapped_array_not_wrapped(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

    cap = capture(rows=[(1,)])
    columns = {"meta": ColumnValue(Any, "json")}
    await insert_tmpl("public.d", columns, [given_row(columns, meta={"k": 1})], key=ItemKey)
    assert isinstance(cap["params"][0], Json)

    cap = capture(rows=[(1,)])
    columns = {"tags": ColumnValue(list[str])}
    await insert_tmpl("public.d", columns, [given_row(columns, tags=["a", "b"])], key=ItemKey)
    # An array is a list, which psycopg adapts (never JSON-wrapped).
    assert cap["params"] == [["a", "b"]]


async def test_insert_binds_a_null_of_a_json_column_as_sql_null_and_each_item_of_an_array_as_json(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

    cap = capture(rows=[(1,)])
    columns = {"meta": ColumnValue(Any, "json"), "tags": ColumnValue(list[Any], "json_array")}
    await insert_tmpl("public.d", columns, [given_row(columns, meta=None, tags=["1", None])])
    meta, (item, null) = cap["params"]
    assert (meta, item.obj, null) == (None, "1", None)


async def test_insert_no_pk_returns_rowcount(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

    cap = capture(rowcount=3)
    columns = {"msg": ColumnValue(str)}
    result = await insert_tmpl("public.log", columns, [given_row(columns, msg="x")], key=None)
    assert "RETURNING" not in rendered(cap)
    assert result == 3


async def test_insert_returns_a_composite_key_as_one_row(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

    cap = capture(rows=[(1, 2)])
    columns = {"a": ColumnValue(int), "b": ColumnValue(int)}
    result = await insert_tmpl("public.link", columns, [given_row(columns, a=1, b=2)], key=LinkKey)
    assert 'RETURNING "a", "b"' in rendered(cap)
    assert [(key.column_a, key.column_b) for key in result] == [(1, 2)]


async def test_insert_empty_values_short_circuits(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

    cap = capture()
    assert await insert_tmpl("public.t", ID, [], key=ItemKey) == []
    assert await insert_tmpl("public.t", ID, [], key=None) == 0
    assert cap["query"] is None


async def test_insert_rogue_column_key_is_quoted(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

    cap = capture(rows=[(1,)])
    rogue = 'evil"; DROP TABLE x; --'
    columns = {rogue: ColumnValue(int)}
    await insert_tmpl("public.t", columns, [given_row(columns, **{rogue: 2})], key=ItemKey)
    # The rogue name is emitted only as a quoted identifier (inner quote doubled).
    assert '"evil""; DROP TABLE x; --"' in rendered(cap)


# --- update -----------------------------------------------------------------


class _Upd(BaseModel):
    name: Optional[str] = None
    qty: Optional[int] = None


async def test_update_exact_sql_and_params(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.update import update_tmpl

    cap = capture(rowcount=1)
    n = await update_tmpl(
        "public.items",
        ITEMS,
        NAME | QTY,
        _Upd(name="a", qty=9),
        where=WhereFilter.model_validate({"id": {"eq": 1}}),
    )
    assert rendered(cap) == 'UPDATE "public"."items" SET "name" = %s, "qty" = %s WHERE "id" = %s'
    assert cap["params"] == ["a", "9", "1"]
    assert n == 1


async def test_update_empty_payload_raises(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.update import update_tmpl

    capture()
    with pytest.raises(ValueError, match="No fields provided to update"):
        await update_tmpl("public.items", ID, NAME, _Upd(), where=WhereFilter.model_validate({"id": {"eq": 1}}))


async def test_update_unfiltered_blocked(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.update import update_tmpl

    capture()
    with pytest.raises(ValueError, match="without a WHERE filter"):
        await update_tmpl("public.items", ID | NAME, NAME, _Upd(name="a"))


class _UpdJson(BaseModel):
    meta: Optional[Any] = None


async def test_update_json_column_wrapped(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.update import update_tmpl

    cap = capture(rowcount=1)
    await update_tmpl(
        "public.d",
        ID,
        {"meta": ColumnValue(Any, "json")},
        _UpdJson(meta={"k": 1}),
        where=WhereFilter.model_validate({"id": {"eq": 1}}),
    )
    assert isinstance(cap["params"][0], Json)


async def test_update_explicit_null_sets_null(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.update import update_tmpl

    cap = capture(rowcount=1)
    # name explicitly sent as None -> SET name = NULL (not dropped from the update).
    n = await update_tmpl(
        "public.items",
        ITEMS,
        NAME | QTY,
        _Upd(name=None),
        where=WhereFilter.model_validate({"id": {"eq": 1}}),
    )
    assert rendered(cap) == 'UPDATE "public"."items" SET "name" = %s WHERE "id" = %s'
    assert cap["params"] == [None, "1"]
    assert n == 1


async def test_update_omitted_field_not_updated(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.update import update_tmpl

    cap = capture(rowcount=1)
    # qty omitted -> only name is in the SET list; qty is left untouched.
    await update_tmpl(
        "public.items",
        ITEMS,
        NAME | QTY,
        _Upd(name="a"),
        where=WhereFilter.model_validate({"id": {"eq": 1}}),
    )
    assert rendered(cap) == 'UPDATE "public"."items" SET "name" = %s WHERE "id" = %s'
    assert cap["params"] == ["a", "1"]


async def test_update_rogue_field_key_is_quoted(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.update import update_tmpl

    class Rogue(BaseModel):
        column: int = Field(alias='evil"; DROP')

    cap = capture(rowcount=1)
    written = {'evil"; DROP': ColumnValue(int)}
    data = Rogue.model_validate({'evil"; DROP': 1})
    await update_tmpl("public.t", ID, written, data, where=WhereFilter.model_validate({"id": {"eq": 1}}))
    assert '"evil""; DROP" = %s' in rendered(cap)


# --- delete -----------------------------------------------------------------


async def test_delete_exact_sql_and_params(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.delete import delete_tmpl

    cap = capture(rowcount=2)
    n = await delete_tmpl("public.items", ID, where=WhereFilter.model_validate({"id": {"eq": 1}}))
    assert rendered(cap) == 'DELETE FROM "public"."items" WHERE "id" = %s'
    assert cap["params"] == ["1"]
    assert n == 2


async def test_delete_unfiltered_blocked(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.delete import delete_tmpl

    capture()
    with pytest.raises(ValueError, match=r"without a WHERE filter.*--allow-unfiltered"):
        await delete_tmpl("public.items", ID)


async def test_delete_supplied_empty_filter_raises(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.delete import delete_tmpl

    capture()
    with pytest.raises(ValueError, match="empty"):
        await delete_tmpl("public.items", ID, where=WhereFilter.model_validate({}))


# --- select -----------------------------------------------------------------


async def test_select_exact_sql_with_offset_and_nulls(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl

    cap = capture(rows=[(1, "a")])
    rows = await select_tmpl(
        "public.items",
        ID | NAME,
        *row_arguments(
            where=WhereFilter.model_validate({"id": {"eq": 1}}),
            order_by=[OrderByItem(field="name", direction="DESC", nulls="LAST")],
            limit=10,
            offset=5,
        ),
    )
    assert rendered(cap) == (
        'SELECT "id", "name" FROM "public"."items" WHERE "id" = %s ORDER BY "name" DESC NULLS LAST LIMIT %s OFFSET %s'
    )
    assert cap["params"] == ["1", 10, 5]
    assert rows == [{"id": 1, "name": "a"}]


async def test_select_maps_rows_to_model(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl

    class Row(BaseModel):
        id: int
        name: Optional[str] = None

    cap = capture(rows=[(1, "a")])
    rows = await select_tmpl("public.items", ID | NAME, *row_arguments(model=Row))
    assert rows == [Row(id=1, name="a")]
    assert rendered(cap) == 'SELECT "id", "name" FROM "public"."items"'


async def test_select_projects_only_exposed_columns(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl

    cap = capture(rows=[(1, "a")])
    # Full allowlist keeps "secret" filterable, but the projection omits it, so
    # the ignored column is never fetched from the database.
    await select_tmpl(
        "public.items",
        ID | NAME | {"secret": ColumnValue(str)},
        *row_arguments(where=WhereFilter.model_validate({"secret": {"eq": "x"}})),
        select_columns=["id", "name"],
    )
    assert rendered(cap) == 'SELECT "id", "name" FROM "public"."items" WHERE "secret" = %s'
    assert '"secret"' in rendered(cap)  # only in the WHERE clause, not the projection
    assert 'SELECT "id", "name" FROM' in rendered(cap)


async def test_select_empty_projection_raises(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl

    capture()
    with pytest.raises(ValueError, match="no columns to project"):
        await select_tmpl("public.items", ID, *row_arguments(), select_columns=[])


async def test_select_supplied_empty_filter_raises(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl

    capture()
    with pytest.raises(ValueError, match="empty"):
        await select_tmpl("public.items", ID, *row_arguments(where=WhereFilter.model_validate({})))


# --- select_joined ----------------------------------------------------------


async def test_select_joined_exact_sql_from_identifier_parts(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.select_joined import select_joined_tmpl

    cap = capture(rows=[(1, "Acme")])
    select_items = [
        (["public", "users", "id"], "public_users_id"),
        (["public", "orgs", "title"], "public_orgs_title"),
    ]
    from_parts = ["public", "users"]
    joins = [(["public", "orgs"], [([(["public", "users", "org_id"], ["public", "orgs", "id"])], [], ["integer"])])]

    rows = await select_joined_tmpl(
        select_items,
        {"public_users_id": ColumnValue(int), "public_orgs_title": ColumnValue(str)},
        from_parts,
        joins,
        *row_arguments(where=WhereFilter.model_validate({"public_users_id": {"eq": 1}})),
    )
    assert rendered(cap) == (
        'SELECT "public"."users"."id", "public"."orgs"."title" '
        'FROM "public"."users" LEFT JOIN "public"."orgs" ON "public"."users"."org_id" = "public"."orgs"."id" '
        'WHERE "public"."users"."id" = %s'
    )
    assert cap["params"] == ["1"]
    assert rows == [{"public_users_id": 1, "public_orgs_title": "Acme"}]


def key_of_two_columns(name, of_y="integer"):
    """The key of ``app.<name>`` to ``app.p``; its column ``py`` is declared as ``of_y``."""
    predicates = [(["app", name, "px"], ["app", "p", "x"]), (["app", name, "py"], ["app", "p", "y"])]
    return predicates, [["app", name, "px"], ["app", name, "py"]], ["integer", of_y]


@pytest.mark.parametrize(
    ("joined", "keys", "on"),
    [
        # A key that holds in every row.
        (
            "alert",
            [
                ([(["app", "alert", "account_id"], ["app", "account", "id"])], [], ["integer"]),
                ([(["app", "alert", "event_id"], ["app", "event", "id"])], [["app", "event", "id"]], ["integer"]),
            ],
            '"app"."alert"."account_id" = "app"."account"."id" '
            'AND ("app"."alert"."event_id" = "app"."event"."id" OR "app"."event"."id" IS NULL)',
        ),
        # Keys on different columns of the table; the table before it may be the one that holds the key.
        (
            "alert",
            [
                ([(["app", "event", "alert_id"], ["app", "alert", "id"])], [["app", "event", "alert_id"]], ["integer"]),
                (
                    [(["app", "alert", "x"], ["app", "pair", "x"]), (["app", "alert", "y"], ["app", "pair", "y"])],
                    [["app", "pair", "x"], ["app", "pair", "y"]],
                    ["integer", "integer"],
                ),
            ],
            '("app"."event"."alert_id" = "app"."alert"."id" '
            'OR ("app"."alert"."x" = "app"."pair"."x" AND "app"."alert"."y" = "app"."pair"."y")) '
            'AND ("app"."event"."alert_id" = "app"."alert"."id" OR "app"."event"."alert_id" IS NULL) '
            'AND (("app"."alert"."x" = "app"."pair"."x" AND "app"."alert"."y" = "app"."pair"."y") '
            'OR ("app"."pair"."x" IS NULL OR "app"."pair"."y" IS NULL))',
        ),
        # Keys that all name the same column of the table, from columns declared alike.
        (
            "account",
            [
                (
                    [(["app", "event", "account_id"], ["app", "account", "id"])],
                    [["app", "event", "account_id"]],
                    ["integer"],
                ),
                (
                    [(["app", "alert", "account_id"], ["app", "account", "id"])],
                    [["app", "alert", "account_id"]],
                    ["integer"],
                ),
            ],
            'CASE WHEN "app"."event"."account_id" IS NOT NULL THEN "app"."event"."account_id" '
            'WHEN "app"."alert"."account_id" IS NOT NULL THEN "app"."alert"."account_id" END = "app"."account"."id" '
            'AND ("app"."event"."account_id" = "app"."account"."id" OR "app"."event"."account_id" IS NULL) '
            'AND ("app"."alert"."account_id" = "app"."account"."id" OR "app"."alert"."account_id" IS NULL)',
        ),
        # Keys that all name the same two columns of the table.
        (
            "p",
            [key_of_two_columns("e"), key_of_two_columns("f")],
            'CASE WHEN "app"."e"."px" IS NOT NULL AND "app"."e"."py" IS NOT NULL THEN "app"."e"."px" '
            'WHEN "app"."f"."px" IS NOT NULL AND "app"."f"."py" IS NOT NULL THEN "app"."f"."px" END = "app"."p"."x" '
            'AND CASE WHEN "app"."e"."px" IS NOT NULL AND "app"."e"."py" IS NOT NULL THEN "app"."e"."py" '
            'WHEN "app"."f"."px" IS NOT NULL AND "app"."f"."py" IS NOT NULL THEN "app"."f"."py" END = "app"."p"."y" '
            'AND (("app"."e"."px" = "app"."p"."x" AND "app"."e"."py" = "app"."p"."y") '
            'OR ("app"."e"."px" IS NULL OR "app"."e"."py" IS NULL)) '
            'AND (("app"."f"."px" = "app"."p"."x" AND "app"."f"."py" = "app"."p"."y") '
            'OR ("app"."f"."px" IS NULL OR "app"."f"."py" IS NULL))',
        ),
        # Keys that name the same column of the table from columns of two collations.
        (
            "p",
            [
                ([(["app", "e", "p"], ["app", "p", "id"])], [["app", "e", "p"]], ['text COLLATE "C"']),
                ([(["app", "l", "p"], ["app", "p", "id"])], [["app", "l", "p"]], ['text COLLATE "en-x-icu"']),
            ],
            '("app"."e"."p" = "app"."p"."id" OR "app"."l"."p" = "app"."p"."id") '
            'AND ("app"."e"."p" = "app"."p"."id" OR "app"."e"."p" IS NULL) '
            'AND ("app"."l"."p" = "app"."p"."id" OR "app"."l"."p" IS NULL)',
        ),
        # The same from columns of two types.
        (
            "p",
            [
                ([(["app", "e", "p"], ["app", "p", "id"])], [["app", "e", "p"]], ["character"]),
                ([(["app", "l", "p"], ["app", "p", "id"])], [["app", "l", "p"]], ["text"]),
            ],
            '("app"."e"."p" = "app"."p"."id" OR "app"."l"."p" = "app"."p"."id") '
            'AND ("app"."e"."p" = "app"."p"."id" OR "app"."e"."p" IS NULL) '
            'AND ("app"."l"."p" = "app"."p"."id" OR "app"."l"."p" IS NULL)',
        ),
        # Keys that name the same two columns of the table, one of them from columns of two types.
        (
            "p",
            [key_of_two_columns("e"), key_of_two_columns("f", of_y="bigint")],
            '(("app"."e"."px" = "app"."p"."x" AND "app"."e"."py" = "app"."p"."y") '
            'OR ("app"."f"."px" = "app"."p"."x" AND "app"."f"."py" = "app"."p"."y")) '
            'AND (("app"."e"."px" = "app"."p"."x" AND "app"."e"."py" = "app"."p"."y") '
            'OR ("app"."e"."px" IS NULL OR "app"."e"."py" IS NULL)) '
            'AND (("app"."f"."px" = "app"."p"."x" AND "app"."f"."py" = "app"."p"."y") '
            'OR ("app"."f"."px" IS NULL OR "app"."f"."py" IS NULL))',
        ),
    ],
)
async def test_select_joined_exact_sql_of_a_table_with_several_keys(capture, joined, keys, on):
    from tai42_mcp_dynamic_postgres.gen.templates.select_joined import select_joined_tmpl

    cap = capture()
    await select_joined_tmpl(
        [(["app", joined, "id"], "joined_id")],
        {"joined_id": ColumnValue(int)},
        ["app", "first"],
        [(["app", joined], keys)],
        *row_arguments(),
    )
    assert rendered(cap).split(" ON ")[1] == on


async def test_select_joined_empty_projection_raises(capture):
    from tai42_mcp_dynamic_postgres.gen.templates.select_joined import select_joined_tmpl

    capture()
    with pytest.raises(ValueError, match="no columns to project"):
        await select_joined_tmpl([], {}, ["public", "users"], [], *row_arguments())
