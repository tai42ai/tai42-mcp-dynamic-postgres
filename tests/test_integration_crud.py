"""End-to-end CRUD tests against a real PostgreSQL instance.

Marked `integration`: they need Docker and the `test-integration` extra, and fail
without either. Run with: pytest -m integration
"""

import datetime
import uuid
from decimal import Decimal

import pytest
from fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field

from given_row import given_row
from row_arguments import row_arguments
from served_tools import run_sql, served
from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValue
from tai42_mcp_dynamic_postgres.gen.filters.models import WhereFilter

pytestmark = pytest.mark.integration


ID = {"id": ColumnValue(int)}
WRITTEN = {"name": ColumnValue(str), "qty": ColumnValue(int)}
COLS = ID | WRITTEN
N = {"n": ColumnValue(int)}


class ItemUpdate(BaseModel):
    name: str | None = None
    qty: int | None = None


class ItemKey(BaseModel):
    model_config = {"serialize_by_alias": True}
    column_id: int = Field(alias="id")


class PairKey(BaseModel):
    model_config = {"serialize_by_alias": True}
    column_a: int = Field(alias="a")
    column_b: int = Field(alias="b")


@pytest.fixture
async def items(db):
    """An empty ``public.items``."""
    from tai42_mcp_dynamic_postgres.database.connection import cursor

    async with cursor() as cur:
        await cur.execute("DROP TABLE IF EXISTS public.items")
        await cur.execute("CREATE TABLE public.items (id serial PRIMARY KEY, name text, qty integer)")
        await cur.connection.commit()


async def test_insert_select_update_delete_roundtrip(items):
    from tai42_mcp_dynamic_postgres.gen.templates.delete import delete_tmpl
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl
    from tai42_mcp_dynamic_postgres.gen.templates.update import update_tmpl

    ids = await insert_tmpl(
        "public.items", WRITTEN, [given_row(WRITTEN, name="a", qty=1), given_row(WRITTEN, name="b", qty=2)], key=ItemKey
    )
    assert len(ids) == 2

    rows = await select_tmpl(
        "public.items", COLS, *row_arguments(where=WhereFilter.model_validate({"name": {"eq": "a"}}))
    )
    assert [r["qty"] for r in rows] == [1]

    updated = await update_tmpl(
        "public.items",
        COLS,
        WRITTEN,
        ItemUpdate(qty=9),
        where=WhereFilter.model_validate({"name": {"eq": "a"}}),
    )
    assert updated == 1

    rows = await select_tmpl(
        "public.items", COLS, *row_arguments(where=WhereFilter.model_validate({"qty": {"gte": 5}}))
    )
    assert [r["name"] for r in rows] == ["a"]

    deleted = await delete_tmpl("public.items", COLS, where=WhereFilter.model_validate({"name": {"eq": "b"}}))
    assert deleted == 1

    remaining = await select_tmpl("public.items", COLS, *row_arguments())
    assert len(remaining) == 1


async def test_select_limit_and_offset(items):
    from tai42_mcp_dynamic_postgres.gen.order.models import OrderByItem
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl

    await insert_tmpl(
        "public.items",
        WRITTEN,
        [given_row(WRITTEN, name="a", qty=1), given_row(WRITTEN, name="b", qty=2), given_row(WRITTEN, name="c", qty=3)],
        key=ItemKey,
    )
    ordered = [OrderByItem(field="qty", direction="ASC")]
    page = await select_tmpl("public.items", COLS, *row_arguments(order_by=ordered, limit=1, offset=1))
    assert [r["qty"] for r in page] == [2]


async def test_unfiltered_update_blocked_by_default(items):
    from tai42_mcp_dynamic_postgres.gen.templates.update import update_tmpl

    with pytest.raises(ValueError, match="without a WHERE filter"):
        await update_tmpl("public.items", COLS, WRITTEN, ItemUpdate(qty=0))


async def test_unfiltered_delete_blocked_by_default(items):
    from tai42_mcp_dynamic_postgres.gen.templates.delete import delete_tmpl

    with pytest.raises(ValueError, match="without a WHERE filter"):
        await delete_tmpl("public.items", COLS)


async def test_unfiltered_delete_allowed_with_flag(items):
    from tai42_mcp_dynamic_postgres.gen.templates.delete import delete_tmpl
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

    await insert_tmpl(
        "public.items", WRITTEN, [given_row(WRITTEN, name="x", qty=1), given_row(WRITTEN, name="y", qty=2)], key=ItemKey
    )
    deleted = await delete_tmpl("public.items", COLS, allow_unfiltered=True)
    assert deleted >= 2


async def test_unfiltered_update_allowed_with_flag(items):
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl
    from tai42_mcp_dynamic_postgres.gen.templates.update import update_tmpl

    await insert_tmpl(
        "public.items", WRITTEN, [given_row(WRITTEN, name="a", qty=1), given_row(WRITTEN, name="b", qty=2)], key=ItemKey
    )
    updated = await update_tmpl("public.items", COLS, WRITTEN, ItemUpdate(qty=0), allow_unfiltered=True)
    assert updated >= 2


async def test_insert_default_column_applies_db_default(db):
    from tai42_mcp_dynamic_postgres.database.connection import cursor
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl

    async with cursor() as cur:
        await cur.execute("DROP TABLE IF EXISTS public.defs")
        await cur.execute("CREATE TABLE public.defs (id serial PRIMARY KEY, n integer NOT NULL DEFAULT 7)")
        await cur.connection.commit()

    # n omitted -> its default (7) is applied, not NULL.
    await insert_tmpl("public.defs", N, [given_row(N)], key=ItemKey)
    rows = await select_tmpl("public.defs", ID | N, *row_arguments())
    assert [r["n"] for r in rows] == [7]


async def test_insert_explicit_null_overrides_default(db):
    from tai42_mcp_dynamic_postgres.database.connection import cursor
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl

    async with cursor() as cur:
        await cur.execute("DROP TABLE IF EXISTS public.defs_null")
        await cur.execute("CREATE TABLE public.defs_null (id serial PRIMARY KEY, n integer DEFAULT 7)")
        await cur.connection.commit()

    # n explicitly sent as None -> NULL is written, even though the column has a
    # DB default. Omitting n applies the default (7).
    await insert_tmpl("public.defs_null", N, [given_row(N, n=None)], key=ItemKey)
    await insert_tmpl("public.defs_null", N, [given_row(N)], key=ItemKey)
    from tai42_mcp_dynamic_postgres.gen.order.models import OrderByItem

    rows = await select_tmpl(
        "public.defs_null", ID | N, *row_arguments(order_by=[OrderByItem(field="id", direction="ASC")])
    )
    assert [r["n"] for r in rows] == [None, 7]


async def test_update_explicit_null_sets_null(db):
    from tai42_mcp_dynamic_postgres.database.connection import cursor
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl
    from tai42_mcp_dynamic_postgres.gen.templates.update import update_tmpl

    async with cursor() as cur:
        await cur.execute("DROP TABLE IF EXISTS public.upd_null")
        await cur.execute("CREATE TABLE public.upd_null (id serial PRIMARY KEY, name text, qty integer)")
        await cur.connection.commit()

    ids = await insert_tmpl("public.upd_null", WRITTEN, [given_row(WRITTEN, name="a", qty=5)], key=ItemKey)

    # Explicit null -> SET name = NULL; qty omitted -> left unchanged (still 5).
    updated = await update_tmpl(
        "public.upd_null",
        COLS,
        WRITTEN,
        ItemUpdate(name=None),
        where=WhereFilter.model_validate({"id": {"eq": ids[0].column_id}}),
    )
    assert updated == 1
    rows = await select_tmpl("public.upd_null", COLS, *row_arguments())
    assert rows[0]["name"] is None
    assert rows[0]["qty"] == 5


async def test_select_does_not_fetch_ignored_columns(db):
    from tai42_mcp_dynamic_postgres.database.connection import cursor
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl

    async with cursor() as cur:
        await cur.execute("DROP TABLE IF EXISTS public.secrets")
        await cur.execute("CREATE TABLE public.secrets (id serial PRIMARY KEY, name text, secret text)")
        await cur.connection.commit()

    columns = {"name": ColumnValue(str), "secret": ColumnValue(str)}
    await insert_tmpl("public.secrets", columns, [given_row(columns, name="a", secret="hidden")], key=ItemKey)

    # "secret" stays filterable via the allowlist, but is excluded from the SQL
    # projection, so the returned rows never carry it.
    rows = await select_tmpl(
        "public.secrets",
        ID | columns,
        *row_arguments(where=WhereFilter.model_validate({"secret": {"eq": "hidden"}})),
        select_columns=["id", "name"],
    )
    assert len(rows) == 1
    assert set(rows[0].keys()) == {"id", "name"}


async def test_native_types_roundtrip(db):
    from tai42_mcp_dynamic_postgres.database.connection import cursor
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl

    async with cursor() as cur:
        await cur.execute("DROP TABLE IF EXISTS public.natives")
        await cur.execute(
            "CREATE TABLE public.natives ("
            "  id serial PRIMARY KEY, uid uuid, ts timestamptz, d date,"
            "  amount numeric(10,2), meta jsonb, tags text[])"
        )
        await cur.connection.commit()

    the_uid = uuid.uuid4()
    columns = {
        "uid": ColumnValue(uuid.UUID),
        "ts": ColumnValue(datetime.datetime),
        "d": ColumnValue(datetime.date),
        "amount": ColumnValue(Decimal),
        "meta": ColumnValue(object, "json"),
        "tags": ColumnValue(list[str]),
    }
    await insert_tmpl(
        "public.natives",
        columns,
        [
            given_row(
                columns,
                uid=the_uid,
                ts=datetime.datetime(2024, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc),
                d=datetime.date(2024, 1, 2),
                amount=Decimal("12.34"),
                meta={"k": 1},
                tags=["x", "y"],
            )
        ],
        key=ItemKey,
    )
    rows = await select_tmpl("public.natives", ID | columns, *row_arguments())
    assert len(rows) == 1
    row = rows[0]
    # The values as they are loaded: a row model would turn a text back into the object.
    assert row["uid"] == the_uid
    assert isinstance(row["ts"], datetime.datetime)
    assert row["d"] == datetime.date(2024, 1, 2)
    assert row["amount"] == Decimal("12.34")
    assert row["meta"] == {"k": 1}
    assert row["tags"] == ["x", "y"]


async def test_insert_on_conflict_do_nothing(db):
    from tai42_mcp_dynamic_postgres.database.connection import cursor
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

    async with cursor() as cur:
        await cur.execute("DROP TABLE IF EXISTS public.uniq")
        await cur.execute("CREATE TABLE public.uniq (id serial PRIMARY KEY, code text UNIQUE)")
        await cur.connection.commit()

    columns = {"code": ColumnValue(str)}
    await insert_tmpl("public.uniq", columns, [given_row(columns, code="x")], key=ItemKey)
    # Conflicting row is skipped (no id returned) instead of raising.
    ids = await insert_tmpl(
        "public.uniq", columns, [given_row(columns, code="x")], raise_on_conflict=False, key=ItemKey
    )
    assert ids == []


async def test_insert_returns_a_composite_key_as_one_row(db):
    from tai42_mcp_dynamic_postgres.database.connection import cursor
    from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

    async with cursor() as cur:
        await cur.execute("DROP TABLE IF EXISTS public.pair")
        await cur.execute("CREATE TABLE public.pair (a integer, b integer, note text, PRIMARY KEY (a, b))")
        await cur.connection.commit()

    columns = {"a": ColumnValue(int), "b": ColumnValue(int), "note": ColumnValue(str)}
    result = await insert_tmpl("public.pair", columns, [given_row(columns, a=1, b=2, note="x")], key=PairKey)
    assert [(key.column_a, key.column_b) for key in result] == [(1, 2)]


async def test_introspect_schema_structured(db):
    from tai42_mcp_dynamic_postgres.database.connection import cursor
    from tai42_mcp_dynamic_postgres.gen.schema.introspect import introspect_schema

    async with cursor() as cur:
        await cur.execute("DROP TABLE IF EXISTS public.child")
        await cur.execute("DROP TABLE IF EXISTS public.parent")
        await cur.execute("CREATE TABLE public.parent (a integer, b integer, PRIMARY KEY (a, b))")
        await cur.execute(
            "CREATE TABLE public.child ("
            "  a integer, b integer, tags text[], embedding vector(3),"
            "  FOREIGN KEY (a, b) REFERENCES public.parent (a, b))"
        )
        await cur.connection.commit()

    tables, fks = await introspect_schema()

    child = tables["public.child"]
    by_name = {c.name: c for c in child.columns}
    assert by_name["tags"].python_type == "Optional[Array[str]]"
    # vector(3) -> the type modifier is stripped, mapped to a list of floats.
    assert by_name["embedding"].python_type == "Optional[Given[List[Given[float]]]]"
    assert child.primary_key == []

    parent = tables["public.parent"]
    assert parent.primary_key == ["a", "b"]

    # Composite FK reconstructed with ordered, aligned columns.
    assert ("public.child", ["a", "b"], "public.parent", ["a", "b"]) in fks


async def test_enum_and_view_generation(db):
    from tai42_mcp_dynamic_postgres.database.connection import cursor
    from tai42_mcp_dynamic_postgres.gen.schema.introspect import introspect_schema

    async with cursor() as cur:
        await cur.execute("DROP VIEW IF EXISTS public.mood_view")
        await cur.execute("DROP TABLE IF EXISTS public.moods")
        await cur.execute("DROP TYPE IF EXISTS mood")
        await cur.execute("CREATE TYPE mood AS ENUM ('sad', 'ok', 'happy')")
        await cur.execute("CREATE TABLE public.moods (id serial PRIMARY KEY, feeling mood)")
        await cur.execute("CREATE VIEW public.mood_view AS SELECT id, feeling FROM public.moods")
        await cur.connection.commit()

    tables, _ = await introspect_schema()

    moods = tables["public.moods"]
    by_name = {c.name: c for c in moods.columns}
    # Enum column maps to str; generation does not abort.
    assert by_name["feeling"].python_type == "Optional[Given[str]]"

    view = tables["public.mood_view"]
    assert view.kind == "v"
    assert view.writable is False


async def test_select_joined_runtime(db):
    from tai42_mcp_dynamic_postgres.database.connection import cursor
    from tai42_mcp_dynamic_postgres.gen.templates.select_joined import select_joined_tmpl

    async with cursor() as cur:
        await cur.execute("DROP TABLE IF EXISTS public.books")
        await cur.execute("DROP TABLE IF EXISTS public.authors")
        await cur.execute("CREATE TABLE public.authors (id serial PRIMARY KEY, name text)")
        await cur.execute(
            "CREATE TABLE public.books (id serial PRIMARY KEY, title text,"
            "  author_id integer REFERENCES public.authors (id))"
        )
        await cur.execute("INSERT INTO public.authors (id, name) VALUES (1, 'Ann')")
        await cur.execute("INSERT INTO public.books (title, author_id) VALUES ('B1', 1)")
        await cur.connection.commit()

    select_items = [
        (["public", "authors", "name"], "public_authors_name"),
        (["public", "books", "title"], "public_books_title"),
    ]
    from_parts = ["public", "authors"]
    joins = [
        (["public", "books"], [([(["public", "authors", "id"], ["public", "books", "author_id"])], [], ["integer"])])
    ]

    rows = await select_joined_tmpl(
        select_items,
        {alias: ColumnValue(str) for _, alias in select_items},
        from_parts,
        joins,
        *row_arguments(where=WhereFilter.model_validate({"public_authors_name": {"eq": "Ann"}})),
    )
    assert rows == [{"public_authors_name": "Ann", "public_books_title": "B1"}]


async def test_knn_filter_runtime(db):
    from tai42_mcp_dynamic_postgres.database.connection import cursor
    from tai42_mcp_dynamic_postgres.gen.templates.select import select_tmpl

    async with cursor() as cur:
        await cur.execute("DROP TABLE IF EXISTS public.vecs")
        await cur.execute("CREATE TABLE public.vecs (id serial PRIMARY KEY, embedding vector(3))")
        await cur.execute("INSERT INTO public.vecs (embedding) VALUES ('[1,0,0]'), ('[0,1,0]')")
        await cur.connection.commit()

    where = WhereFilter.model_validate(
        {"embedding": {"knn": {"query": [1.0, 0.0, 0.0], "distance": "l2", "threshold": 0.5}}}
    )
    rows = await select_tmpl(
        "public.vecs", ID | {"embedding": ColumnValue(list[float], "vector")}, *row_arguments(where=where)
    )
    assert [r["id"] for r in rows] == [1]


async def test_server_starts_and_serves_generated_tools(items):
    # End-to-end FastMCP v3 startup: generate tools, run the app in-memory,
    # then list and call a tool.
    from fastmcp import Client

    from tai42_mcp_dynamic_postgres.core.app import mcp_app
    from tai42_mcp_dynamic_postgres.gen.loader import load_dynamic_tools

    await load_dynamic_tools(overwrite=True, readonly=False)

    async with Client(mcp_app) as client:
        tools = await client.list_tools()
        names = {t.name for t in tools}
        assert any(n.startswith("select_public_items") for n in names)
        assert any(n.startswith("insert_public_items") for n in names)

        result = await client.call_tool("select_public_items", {})
        assert result is not None


@pytest.mark.usefixtures("db")
async def test_a_write_is_told_which_columns_take_a_null_and_which_may_be_left_out():
    await run_sql(
        "DROP SCHEMA IF EXISTS app CASCADE",
        "CREATE SCHEMA app",
        "CREATE TABLE app.t (key int PRIMARY KEY, n int NOT NULL DEFAULT 7, state text DEFAULT 'open', note text)",
    )
    async with served() as call:
        takes_null = {"key": False, "n": False, "state": True, "note": True}
        inserted = call.tools["insert_app_t"].inputSchema["properties"]["params"]["items"]
        updated = call.tools["update_app_t"].inputSchema["$defs"]["UpdateRow_app_t"]
        for row, required in ((inserted, ["key"]), (updated, [])):
            assert {name: "null" in str(column) for name, column in row["properties"].items()} == takes_null
            assert row.get("required", []) == required
            # What a column left out is, no null tells: its default in the database, or the value it has.
            assert not [name for name, column in row["properties"].items() if "default" in column]

        await call("insert_app_t", params=[{"key": 1}, {"key": 2, "n": 5, "state": None}])
        assert await call("select_app_t", order_by=[{"field": "key"}]) == [
            {"key": 1, "n": 7, "state": "open", "note": None},
            {"key": 2, "n": 5, "state": None, "note": None},
        ]
        with pytest.raises(ToolError, match=r"params\.0\.n\n +Input should be a valid integer"):
            await call("insert_app_t", params=[{"key": 3, "n": None}])
        with pytest.raises(ToolError, match=r"data\.n\n +Input should be a valid integer"):
            await call("update_app_t", data={"n": None}, where={"key": {"eq": 1}})
        assert await call("update_app_t", data={"note": "x"}, where={"key": {"eq": 1}}) == 1
        assert await call("select_app_t", where={"note": {"eq": "x"}}) == [
            {"key": 1, "n": 7, "state": "open", "note": "x"}
        ]


@pytest.mark.usefixtures("db")
@pytest.mark.parametrize(
    ("of_parent", "of_child", "joined_on"),
    [
        ("a_key", "m_key", "app.parent.child_id = app.child.id"),
        ("z_key", "m_key", "app.child.parent_id = app.parent.id"),
    ],
)
async def test_two_tables_that_refer_to_each_other_are_joined_on_the_first_key_by_name(of_parent, of_child, joined_on):
    await run_sql(
        "DROP SCHEMA IF EXISTS app CASCADE",
        "CREATE SCHEMA app",
        "CREATE TABLE app.parent (id int PRIMARY KEY, child_id int)",
        "CREATE TABLE app.child (id int PRIMARY KEY, parent_id int)",
        f"ALTER TABLE app.parent ADD CONSTRAINT {of_parent} FOREIGN KEY (child_id) REFERENCES app.child",
        f"ALTER TABLE app.child ADD CONSTRAINT {of_child} FOREIGN KEY (parent_id) REFERENCES app.parent",
    )
    for group in (["app.parent", "app.child"], ["app.child", "app.parent"]):
        async with served(select_joined=[group]) as call:
            tool = call.tools[f"select_joined_app_{'_'.join(name.removeprefix('app.') for name in group)}"]
            assert f"Joined on: {joined_on}." in tool.description


@pytest.mark.usefixtures("db")
async def test_a_joined_table_is_joined_on_its_key_with_every_table_before_it():
    await run_sql(
        "DROP SCHEMA IF EXISTS app CASCADE",
        "CREATE SCHEMA app",
        "CREATE TABLE app.account (id int PRIMARY KEY)",
        "CREATE TABLE app.event (id int PRIMARY KEY, account_id int REFERENCES app.account)",
        "CREATE TABLE app.alert (id int PRIMARY KEY, account_id int REFERENCES app.account,"
        " event_id int REFERENCES app.event)",
        "INSERT INTO app.account VALUES (1), (2), (3)",
        "INSERT INTO app.event VALUES (10, 1), (11, 1), (30, 3), (40, NULL)",
        "INSERT INTO app.alert VALUES (100, 1, 10), (101, 1, 11), (102, 2, NULL), (103, 3, 40)",
    )
    tables = {name: f"app.{name}" for name in ("account", "event", "alert")}
    # A row whose event or alert is not there keeps what its other tables hold.
    for names, joined_on, expected in (
        (
            ["account", "event", "alert"],
            "app.alert.account_id = app.account.id, app.alert.event_id = app.event.id",
            [(1, 10, 100), (1, 11, 101), (2, None, 102), (3, 30, None)],
        ),
        (
            ["event", "alert", "account"],
            "app.event.account_id = app.account.id, app.alert.account_id = app.account.id",
            [(10, 100, 1), (11, 101, 1), (30, None, 3), (40, 103, 3)],
        ),
    ):
        async with served(select_joined=[[tables[name] for name in names]]) as call:
            tool = f"select_joined_app_{'_'.join(names)}"
            assert f", {joined_on}." in call.tools[tool].description
            fields = [f"app_{name}_id" for name in names]
            rows = await call(tool, order_by=[{"field": field} for field in fields])
            assert [tuple(row[field] for field in fields) for row in rows] == expected


@pytest.mark.usefixtures("db")
@pytest.mark.parametrize(
    ("e_type", "l_type", "value", "of_p", "of_e"),
    [
        (
            'text COLLATE "C"',
            'text COLLATE "en-x-icu"',
            "a",
            "INSERT INTO app.p VALUES ('a')",
            "INSERT INTO app.e VALUES (10, 1, NULL), (20, 2, 'a')",
        ),
        # A char(5) cannot refer to a text that ends in a blank.
        (
            "char(5)",
            "text",
            "ab ",
            "INSERT INTO app.p VALUES ('ab ')",
            "INSERT INTO app.e VALUES (10, 1, NULL), (20, 2, NULL)",
        ),
    ],
)
async def test_a_table_keyed_from_two_tables_by_columns_declared_unlike_is_joined_on_the_key_that_holds(
    e_type, l_type, value, of_p, of_e
):
    await run_sql(
        "DROP SCHEMA IF EXISTS app CASCADE",
        "CREATE SCHEMA app",
        "CREATE TABLE app.p (id text PRIMARY KEY)",
        "CREATE TABLE app.top (id int PRIMARY KEY)",
        f"CREATE TABLE app.e (id int PRIMARY KEY, top int REFERENCES app.top, p {e_type} REFERENCES app.p)",
        f"CREATE TABLE app.l (id int PRIMARY KEY, top int REFERENCES app.top, p {l_type} REFERENCES app.p)",
        of_p,
        "INSERT INTO app.top VALUES (1), (2)",
        of_e,
        "INSERT INTO app.l SELECT 10 * top.id, top.id, p.id FROM app.top, app.p",
    )
    async with served(select_joined=[["app.top", "app.e", "app.l", "app.p"]]) as call:
        rows = await call("select_joined_app_top_e_l_p", order_by=[{"field": "app_top_id"}])
        assert [row["app_p_id"] for row in rows] == [value, value]


@pytest.mark.usefixtures("db")
async def test_a_joined_table_is_joined_on_the_key_that_holds_where_another_ones_table_has_no_row():
    await run_sql(
        "DROP SCHEMA IF EXISTS app CASCADE",
        "CREATE SCHEMA app",
        "CREATE TABLE app.a (id int PRIMARY KEY)",
        "CREATE TABLE app.b (id int PRIMARY KEY, a_id int REFERENCES app.a)",
        "CREATE TABLE app.c (id int PRIMARY KEY, a_id int REFERENCES app.a)",
        "CREATE TABLE app.d (id int PRIMARY KEY, b_id int REFERENCES app.b, c_id int REFERENCES app.c)",
        "INSERT INTO app.a VALUES (1), (3)",
        "INSERT INTO app.b VALUES (10, 1)",
        "INSERT INTO app.c VALUES (20, 1), (30, 3)",
        "INSERT INTO app.d VALUES (100, 10, 20), (300, NULL, 30)",
    )
    async with served(select_joined=[[f"app.{name}" for name in "abcd"]]) as call:
        fields = [f"app_{name}_id" for name in "abcd"]
        rows = await call("select_joined_app_a_b_c_d", order_by=[{"field": fields[0]}])
        assert [tuple(row[field] for field in fields) for row in rows] == [(1, 10, 20, 100), (3, None, 30, 300)]


@pytest.mark.usefixtures("db")
@pytest.mark.parametrize("pg_dsn", ["pgvector/pgvector:pg18"], indirect=True)
async def test_a_column_whose_not_null_is_not_validated_is_read_with_its_nulls_and_written_without():
    await run_sql(
        "CREATE SCHEMA app",
        "CREATE TABLE app.t (key int PRIMARY KEY, n int, m int NOT NULL)",
        "INSERT INTO app.t VALUES (1, NULL, 1), (2, 5, 2)",
        "ALTER TABLE app.t ADD CONSTRAINT filled NOT NULL n NOT VALID",
    )
    async with served() as call:
        rows = [{"key": 1, "n": None, "m": 1}, {"key": 2, "n": 5, "m": 2}]
        assert await call("select_app_t", order_by=[{"field": "key"}]) == rows
        assert await call("select_app_t", where={"n": {"is_null": True}}) == rows[:1]
        columns = call.tools["select_app_t"].outputSchema["properties"]["result"]["items"]["properties"]
        assert [name for name, column in columns.items() if "null" in str(column)] == ["n"]
        assert call.tools["insert_app_t"].inputSchema["properties"]["params"]["items"]["required"] == ["key", "n", "m"]
        with pytest.raises(ToolError, match=r"data\.n\n +Input should be a valid integer"):
            await call("update_app_t", data={"n": None}, where={"key": {"eq": 2}})
        assert await call("update_app_t", data={"n": 3}, where={"n": {"is_null": True}}) == 1

    await run_sql("ALTER TABLE app.t VALIDATE CONSTRAINT filled")
    async with served() as call:
        columns = call.tools["select_app_t"].outputSchema["properties"]["result"]["items"]["properties"]
        assert "null" not in str(columns["n"])


@pytest.mark.usefixtures("db")
async def test_a_column_is_never_null_only_where_every_table_read_through_its_own_has_it_so():
    await run_sql(
        "DROP SCHEMA IF EXISTS app CASCADE",
        "CREATE SCHEMA app",
        "CREATE TABLE app.top (key int NOT NULL, n int)",
        "CREATE TABLE app.middle () INHERITS (app.top)",
        # Its columns stand in another order than those of the tables above it.
        "CREATE TABLE app.leaf (n int, key int NOT NULL)",
        "ALTER TABLE app.leaf INHERIT app.middle",
        "ALTER TABLE ONLY app.top ALTER n SET NOT NULL",
        "ALTER TABLE ONLY app.middle ALTER n SET NOT NULL",
        "INSERT INTO app.top VALUES (1, 1)",
        "INSERT INTO app.leaf (key) VALUES (2)",
        "CREATE TABLE app.parted (key int NOT NULL, n int NOT NULL) PARTITION BY RANGE (key)",
        "CREATE TABLE app.half PARTITION OF app.parted FOR VALUES FROM (0) TO (10) PARTITION BY RANGE (key)",
        "CREATE TABLE app.quarter PARTITION OF app.half FOR VALUES FROM (0) TO (5)",
        "INSERT INTO app.parted VALUES (1, 1)",
    )
    async with served() as call:

        def may_be_null(table):
            columns = call.tools[f"select_app_{table}"].outputSchema["properties"]["result"]["items"]["properties"]
            return [name for name, column in columns.items() if "null" in str(column)]

        for table in ("top", "middle", "leaf"):
            assert may_be_null(table) == ["n"], table
        for table in ("parted", "half", "quarter"):
            assert may_be_null(table) == [], table
            assert await call(f"select_app_{table}") == [{"key": 1, "n": 1}]
        rows = [{"key": 1, "n": 1}, {"key": 2, "n": None}]
        assert await call("select_app_top", order_by=[{"field": "key"}]) == rows
        assert await call("select_app_middle") == rows[1:]
        with pytest.raises(ToolError, match=r"params\.0\.n\n +Input should be a valid integer"):
            await call("insert_app_top", params=[{"key": 3, "n": None}])
