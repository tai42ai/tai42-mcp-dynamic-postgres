"""What a filter reaches in a real PostgreSQL, through the generated tools."""

import pytest
from fastmcp.exceptions import ToolError

from served_tools import run_sql, served

pytestmark = pytest.mark.integration


async def test_a_null_comparison_deletes_nothing(db):
    await run_sql(
        "DROP TABLE IF EXISTS public.kept",
        "CREATE TABLE public.kept (tenant int, closed timestamptz)",
        "INSERT INTO public.kept VALUES (1, NULL), (1, now()), (2, NULL)",
    )
    async with served() as call:
        with pytest.raises(ToolError, match="is_null"):
            await call("delete_public_kept", where={"tenant": {"eq": 1}, "closed": {"eq": None}})
        for operators in ({"in": [1, None]}, {"not_in": [1, None]}, {"between": [None, 3]}):
            for tool in ("select_public_kept", "delete_public_kept"):
                with pytest.raises(ToolError, match=r"'tenant' holds a null in its list.*is_null"):
                    await call(tool, where={"tenant": operators})
        assert len(await call("select_public_kept")) == 3
        where = {"tenant": {"eq": 1}, "closed": {"is_null": True}}
        assert await call("delete_public_kept", where=where) == 1


@pytest.mark.parametrize("sql_type", ["json", "jsonb"])
async def test_a_json_column_is_filtered_by_value(db, sql_type):
    values = [{"k": 1}, "x", "1", 1, [1, 2], True]
    await run_sql(
        "DROP TABLE IF EXISTS public.docs",
        f"CREATE TABLE public.docs (id serial PRIMARY KEY, meta {sql_type}, tags {sql_type}[])",
    )
    async with served(select_joined=None) as call:
        await call("insert_public_docs", params=[{"meta": value, "tags": [value]} for value in values])

        async def matching(field, **operators):
            return [row["id"] for row in await call("select_public_docs", where={field: operators})]

        for position, value in enumerate(values, start=1):
            assert await matching("meta", eq=value) == [position]
            assert await matching("tags", eq=[value]) == [position]
        assert await matching("meta", ne={"k": 1}) == [2, 3, 4, 5, 6]
        assert await matching("meta", **{"in": [{"k": 1}, "x"]}) == [1, 2]
        assert await matching("meta", not_in=[{"k": 1}, "x"]) == [3, 4, 5, 6]
        assert await call("update_public_docs", data={"meta": 2}, where={"meta": {"eq": {"k": 1}}}) == 1
        assert await call("delete_public_docs", where={"meta": {"eq": "x"}}) == 1


async def test_a_json_column_that_holds_what_jsonb_cannot_is_asked_whether_it_is_null(db):
    await run_sql("DROP TABLE IF EXISTS public.docs", "CREATE TABLE public.docs (id serial PRIMARY KEY, meta json)")
    async with served() as call:
        await call("insert_public_docs", params=[{"meta": "x\0y"}, {"meta": None}])
        rows = await call("select_public_docs", where={"meta": {"is_null": False}})
        assert rows == [{"id": 1, "meta": "x\0y"}]
        assert await call("delete_public_docs", where={"meta": {"is_null": True}}) == 1


@pytest.mark.parametrize("sql_type", ["json", "jsonb"])
async def test_a_json_null_is_a_null_to_a_filter_as_it_is_to_select(db, sql_type):
    await run_sql(
        "DROP TABLE IF EXISTS public.leaf, public.docs",
        f"CREATE TABLE public.docs (id int PRIMARY KEY, meta {sql_type})",
        "CREATE TABLE public.leaf (id int PRIMARY KEY, docs_id int REFERENCES public.docs)",
        """INSERT INTO public.docs VALUES (1, 'null'), (2, NULL), (3, ' null '), (4, '"null"'), (5, '{"k": null}')""",
        "INSERT INTO public.leaf VALUES (1, 1), (2, 2), (3, 3), (4, 4), (5, 5), (6, NULL)",
    )
    async with served(select_joined=[["public.leaf", "public.docs"]]) as call:
        for tool, key, field in (
            ("select_public_docs", "id", "meta"),
            ("select_joined_public_leaf_docs", "public_leaf_id", "public_docs_meta"),
        ):
            rows = await call(tool)
            for is_null in (True, False):
                shown = {row[key] for row in rows if (row[field] is None) == is_null}
                for where in ({field: {"is_null": is_null}}, {"NOT": {field: {"is_null": not is_null}}}):
                    assert {row[key] for row in await call(tool, where=where)} == shown, where
        third = {"id": {"eq": 3}, "meta": {"is_null": True}}
        assert await call("update_public_docs", data={"meta": 1}, where=third) == 1
        await run_sql("DELETE FROM public.leaf")
        assert await call("delete_public_docs", where={"meta": {"is_null": False}}) == 3
        assert [row["id"] for row in await call("select_public_docs")] == [1, 2]


@pytest.mark.parametrize("sql_type", ["json", "jsonb"])
async def test_a_json_null_is_compared_with_nothing_and_ordered_as_a_null(db, sql_type):
    await run_sql(
        "DROP TABLE IF EXISTS public.leaf, public.docs",
        f"CREATE TABLE public.docs (id int PRIMARY KEY, meta {sql_type})",
        "INSERT INTO public.docs VALUES (1, 'null'), (2, NULL), (3, '1'), (4, '7')",
    )
    async with served() as call:
        for where, ids in (
            ({"meta": {"ne": 1}}, [4]),
            ({"meta": {"lt": 5}}, [3]),
            ({"meta": {"not_in": [1]}}, [4]),
            ({"meta": {"between": ["", 5]}}, [3]),
            ({"NOT": {"meta": {"eq": 1}}}, [4]),
            ({"meta": {"is_null": True}}, [1, 2]),
            ({"meta": {"is_null": False}}, [3, 4]),
        ):
            assert [row["id"] for row in await call("select_public_docs", where=where)] == ids, where
        for nulls, ids in (("FIRST", [1, 2, 3, 4]), ("LAST", [3, 4, 1, 2])):
            order_by = [{"field": "meta", "nulls": nulls}, {"field": "id"}]
            assert [row["id"] for row in await call("select_public_docs", order_by=order_by)] == ids
        assert await call("update_public_docs", data={"meta": 2}, where={"meta": {"lt": 5}}) == 1
        assert await call("delete_public_docs", where={"meta": {"ne": 1}}) == 2
        assert [row["id"] for row in await call("select_public_docs", order_by=[{"field": "id"}])] == [1, 2]


@pytest.mark.parametrize("sql_type", ["json", "jsonb"])
async def test_a_json_null_inside_an_array_is_a_null_to_a_filter_as_it_is_to_select(db, sql_type):
    await run_sql(
        "DROP TABLE IF EXISTS public.leaf, public.docs",
        f"CREATE TABLE public.docs (id int PRIMARY KEY, tags {sql_type}[])",
        # An item in quotes is the JSON null, and one without them SQL's.
        r"""INSERT INTO public.docs VALUES (1, '{"null",1}'), (2, '{NULL,1}'), (3, NULL), (4, '{2}'), (5, '{}'),
            (6, '{"{\"k\": null}","\"null\""}')""",
    )
    async with served() as call:

        async def ids(**asked):
            return [row["id"] for row in await call("select_public_docs", **{"order_by": [{"field": "id"}], **asked})]

        shown = [row["tags"] for row in await call("select_public_docs", order_by=[{"field": "id"}])]
        assert shown == [[None, 1], [None, 1], None, [2], [], [{"k": None}, "null"]]
        for operators, matched in (
            ({"eq": [None, 1]}, [1, 2]),
            ({"ne": [None, 1]}, [4, 5, 6]),
            ({"in": [[None, 1], [2]]}, [1, 2, 4]),
            ({"not_in": [[None, 1]]}, [4, 5, 6]),
            ({"eq": [{"k": None}, "null"]}, [6]),
            ({"is_null": True}, [3]),
        ):
            assert await ids(where={"tags": operators}) == matched, operators
        assert await ids(order_by=[{"field": "tags", "nulls": "LAST"}, {"field": "id"}]) == [5, 4, 6, 1, 2, 3]
        assert await call("delete_public_docs", where={"tags": {"ne": [None, 1]}}) == 3
        assert await ids() == [1, 2, 3]


async def test_a_numeric_is_matched_whole_by_a_string_and_by_the_number_json_carries(db):
    await run_sql(
        "DROP TABLE IF EXISTS public.sums",
        "CREATE TABLE public.sums (n numeric(20,4))",
        "INSERT INTO public.sums VALUES (1234567890123.4567), (1234567890123.4568)",
    )
    low, high = {"n": "1234567890123.4567"}, {"n": "1234567890123.4568"}
    async with served() as call:
        for operators, row in (
            ({"eq": low["n"]}, low),
            ({"in": [low["n"]]}, low),
            ({"eq": high["n"]}, high),
            # The double nearest to the number written is the one of the other row.
            ({"eq": 1234567890123.4567}, high),
            ({"between": [1234567890123.4567, 1234567890123.4567]}, high),
        ):
            assert await call("select_public_sums", where={"n": operators}) == [row], operators
        assert await call("delete_public_sums", where={"n": {"eq": 1234567890123.4567}}) == 1
        assert await call("select_public_sums") == [low]


async def test_a_json_column_of_a_joined_table_is_filtered_by_value(db):
    await run_sql(
        "DROP TABLE IF EXISTS public.line, public.head",
        "CREATE TABLE public.head (id int PRIMARY KEY, meta jsonb)",
        "CREATE TABLE public.line (id int PRIMARY KEY, head_id int REFERENCES public.head, note text)",
        """INSERT INTO public.head VALUES (1, '{"k": 1}'), (2, '"x"')""",
        "INSERT INTO public.line VALUES (1, 1, 'a'), (2, 2, 'b')",
    )
    async with served(select_joined=[["public.line", "public.head"]]) as call:
        tool = "select_joined_public_line_head"
        assert "public.line.head_id = public.head.id" in call.tools[tool].description
        (row,) = await call(tool, where={"public_head_meta": {"eq": {"k": 1}}})
        assert row["public_line_note"] == "a"


async def test_a_joined_column_whose_name_is_longer_than_postgresql_takes_keeps_its_value(db):
    # The two fields of the joined table are the same in the 63 bytes PostgreSQL keeps of a name.
    table, column = "numbered_and_dated_measurement_records", "recorded_reading_of_the_"
    await run_sql(
        f"DROP TABLE IF EXISTS public.entry, public.{table}",
        f"CREATE TABLE public.{table} (id int PRIMARY KEY, {column}first text NOT NULL, {column}second text NOT NULL)",
        f"CREATE TABLE public.entry (id int PRIMARY KEY, record int REFERENCES public.{table})",
    )
    first, second = (f"public_{table}_{column}{which}" for which in ("first", "second"))
    async with served(select_joined=[["public.entry", f"public.{table}"], [f"public.{table}", "public.entry"]]) as call:
        await call(f"insert_public_{table}", params=[{"id": 1, f"{column}first": "low", f"{column}second": "high"}])
        await call("insert_public_entry", params=[{"id": 7, "record": 1}])
        for tool in (f"select_joined_public_entry_{table}", f"select_joined_public_{table}_entry"):
            (row,) = await call(tool, where={second: {"eq": "high"}}, order_by=[{"field": first}])
            assert (row[first], row[second], row["public_entry_id"]) == ("low", "high", 7)


async def test_a_threshold_of_inner_product_is_the_negative_of_the_product(db):
    await run_sql(
        "DROP TABLE IF EXISTS public.points",
        "CREATE TABLE public.points (id int PRIMARY KEY, at vector(2))",
        "INSERT INTO public.points VALUES (1, '[1,0]'), (2, '[0,1]'), (3, '[-1,0]')",
    )
    async with served() as call:
        described = call.tools["select_public_points"].inputSchema["$defs"]["KnnOp"]["description"]
        assert "a threshold of -0.8 keeps the rows whose inner product is above 0.8" in " ".join(described.split())
        where = {"at": {"knn": {"query": [1, 0], "distance": "inner_product", "threshold": -0.8}}}
        assert [row["id"] for row in await call("select_public_points", where=where)] == [1]


async def test_a_knn_order_runs_in_the_direction_of_its_item(db):
    await run_sql(
        "DROP TABLE IF EXISTS public.points",
        "CREATE TABLE public.points (id int PRIMARY KEY, at vector(2))",
        "INSERT INTO public.points VALUES (1, '[1,0]'), (2, '[5,0]')",
    )
    async with served() as call:
        for direction, first in (("ASC", 1), ("DESC", 2)):
            order = [{"field": "at", "direction": direction, "knn": {"query": [0, 0]}}]
            assert (await call("select_public_points", order_by=order))[0]["id"] == first
