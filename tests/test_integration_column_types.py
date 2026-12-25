"""Each supported column type, written and read back through the generated tools of a real PostgreSQL."""

import pytest
from fastmcp.exceptions import ToolError

from served_tools import database_set, run_sql, served, stored
from tai42_mcp_dynamic_postgres.database.connection import cursor
from tai42_mcp_dynamic_postgres.gen.schema.codegen import SQL_TO_PYTHON

pytestmark = pytest.mark.integration

# PostgreSQL's own names of the types that are served, enums aside.
SERVED_TYPES = {
    *("int2", "int4", "int8", "float4", "float8", "numeric", "bool", "text", "varchar", "bpchar", "uuid"),
    *("date", "time", "timetz", "timestamp", "timestamptz", "interval"),
    *("json", "jsonb", "bytea", "inet", "cidr", "macaddr", "vector"),
}

# The type in each form a column, or the element of an array, may be declared in; what is inserted, and what is read
# back where it is not the same.
FORMS = [
    ("varchar", "a"),
    ("varchar(3)", "a"),
    ("bpchar", "ab "),
    ("char", "a"),
    ("char(3)", "ab", "ab "),
    ("numeric(5,2)", "12.30"),
    ("timestamp(3)", "2024-01-02T03:04:05"),
    ("timestamptz(3)", "2024-01-02T03:04:05Z"),
    ("time(3)", "03:04:05"),
    ("timetz", "03:04:05Z"),
    ("timetz(3)", "03:04:05Z"),
    ("cidr", "10.0.0.0/8"),
    ("macaddr", "08:00:2b:01:02:03"),
    ("interval", "3 years 5 mons 4 days 07:08:09.125"),
    ("interval(3)", "4 days 07:08:09.125"),
    ("interval year", "3 years"),
    ("interval month", "5 mons"),
    ("interval day", "4 days"),
    ("interval hour", "07:00:00"),
    ("interval minute", "00:08:00"),
    ("interval second", "00:00:09.125"),
    ("interval second(3)", "00:00:09.125"),
    ("interval year to month", "3 years 5 mons"),
    ("interval day to hour", "4 days 07:00:00"),
    ("interval day to minute", "4 days 07:08:00"),
    ("interval day to second", "4 days 07:08:09.125"),
    ("interval day to second(3)", "4 days 07:08:09.125"),
    ("interval hour to minute", "07:08:00"),
    ("interval hour to second", "07:08:09.125"),
    ("interval hour to second(3)", "07:08:09.125"),
    ("interval minute to second", "00:08:09.125"),
    ("interval minute to second(3)", "00:08:09.125"),
]

# The type, what is inserted, and what is read back where it is not the same.
VALUES = [
    ("smallint", 1),
    ("int", 5),
    ("bigint", 2**60),
    ("real", 1.5),
    ("real", 0.1),
    ("double precision", "NaN"),
    ("double precision", "-Infinity"),
    ("numeric(10,2)", "12.34"),
    ("numeric", 12.34, "12.34"),
    ("numeric(20,4)", "1234567890123.4567"),
    ("numeric", "NaN"),
    ("numeric", "Infinity"),
    ("double precision", 1e300),
    ("boolean", False),
    ("text", 'a,b {x} "q" \\ NULL'),
    ("char(2)", "ab"),
    ("uuid", "6d2f6a2e-3d8e-4e0b-9a52-1f6f2b7f7c11"),
    ("date", "2024-01-02"),
    ("timestamptz", "2024-01-02T03:04:05Z"),
    ("timestamptz", "2024-01-02T03:04:05+05:00", "2024-01-01T22:04:05Z"),
    ("timestamptz", "2024-01-02T03:04:05", "2024-01-02T03:04:05Z"),
    ("time", "03:04:05"),
    ("timetz", "12:00:00+00:44:30"),
    # What Python's dates and times cannot hold.
    ("date", "infinity"),
    ("date", "0044-03-15 BC"),
    ("date", "10000-01-01"),
    ("timestamp", "-infinity"),
    ("timestamp", "0044-03-15 12:30:00.5 BC"),
    ("timestamptz", "infinity"),
    ("timestamptz", "10000-01-01 00:00:00+00"),
    ("time", "24:00:00"),
    ("timetz", "24:00:00+02"),
    ("jsonb", {"k": [1, None]}),
    ("json", "text"),
    ("bytea", "\\x89ff00"),
    ("bytea", "abc", "\\x616263"),
    ("inet", "10.0.0.1"),
    ("inet", "::1/64"),
    ('app."EventStatus"', "In progress"),
    ("app.mood", "ok"),
    ("vector(2)", [1.0, 2.5]),
    ("vector", [1.0, 2.5]),
    ("int[]", [1, None]),
    ("int[]", [[1, 2], [3, None]]),
    ("smallint[]", [1]),
    ("bigint[]", [1, 2**60]),
    ("real[]", [0.1, None]),
    ("int[]", []),
    ("boolean[]", [True, None, False]),
    ("text[]", ["a", None, "NULL", "", "a,b", "{x}", 'q"\\']),
    ("float8[]", ["NaN", 1.5, None]),
    ("numeric[]", ["NaN", "1.5"]),
    ("uuid[]", ["6d2f6a2e-3d8e-4e0b-9a52-1f6f2b7f7c11"]),
    ("date[]", ["2024-01-02", None]),
    ("date[]", ["2024-01-02", "infinity", None]),
    ("timestamp[]", ["2024-01-02T03:04:05", None]),
    ("timestamptz[]", ["2024-01-02T03:04:05Z", "-infinity"]),
    ("time[]", ["03:04:05", "24:00:00"]),
    ("bytea[]", ["\\x89ff", None]),
    ("inet[]", ["10.0.0.1", None]),
    ('app."EventStatus"[]', ["In progress", None]),
    ('app."EventStatus"[]', [["In progress"], ["new"]]),
    ("jsonb[]", ["1", 1, True, {"a": 1}, [1, 2], None, "x"]),
    ("json[]", ["x", None]),
    *FORMS,
    *((f"{sql_type}[]", *([value, None] for value in values)) for sql_type, *values in FORMS),
]


@pytest.fixture
async def schema(db):
    await run_sql(
        "DROP SCHEMA IF EXISTS app CASCADE",
        "CREATE SCHEMA app",
        "CREATE TYPE app.\"EventStatus\" AS ENUM ('new', 'In progress')",
        "CREATE TYPE app.mood AS ENUM ('ok')",
        "CREATE DOMAIN app.short AS text",
    )


@pytest.fixture
async def filled(schema):
    """Make the table ``app.t`` with a column per entry of VALUES; return a row of what is inserted."""
    columns = ", ".join(f"c{n} {value[0]}" for n, value in enumerate(VALUES))
    await run_sql(f"CREATE TABLE app.t (id serial PRIMARY KEY, {columns})")
    return {f"c{n}": value[1] for n, value in enumerate(VALUES)}


@pytest.fixture
async def table_per_type(schema):
    """Make a table ``app.t<n>`` with one column ``v`` for each entry of VALUES."""
    await run_sql(*(f"CREATE TABLE app.t{n} (v {value[0]})" for n, value in enumerate(VALUES)))


# Every name PostgreSQL gives a column of a type, or of its array, that it reads as a type itself; the numbers of a
# modifier are "n". The fields of an interval are the 15 bits of its modifier above the 16 of its precision. For the
# other types the same numbers are a length, a precision or a scale.
SPELLINGS_FUNCTION = r"""
    CREATE FUNCTION app.spellings(kind oid) RETURNS SETOF text LANGUAGE plpgsql AS $$
    DECLARE spelling text; modifier int;
    BEGIN
        RETURN NEXT format_type(kind, -1);
        FOR fields IN 0..CASE WHEN kind IN ('interval'::regtype, 'interval[]'::regtype) THEN 32767 ELSE 5 END LOOP
            FOREACH modifier IN ARRAY ARRAY[fields << 16 | 6, fields << 16 | 65535] LOOP
                BEGIN
                    spelling := format_type(kind, modifier);
                    EXECUTE 'SELECT NULL::' || spelling;
                    RETURN NEXT regexp_replace(spelling, '\(.*\)', '(n)');
                EXCEPTION WHEN OTHERS THEN NULL;
                END;
            END LOOP;
        END LOOP;
    END $$
"""


async def test_every_name_postgresql_gives_a_served_type_has_a_value_here(filled):
    await run_sql(SPELLINGS_FUNCTION)
    async with cursor() as cur:
        await cur.execute(
            "SELECT typname, format_type(oid, NULL) FROM pg_type WHERE typtype = 'b' AND typcategory <> 'A'"
            " AND typnamespace IN ('pg_catalog'::regnamespace, 'public'::regnamespace)"
        )
        served_names = {typname: name for typname, name in await cur.fetchall() if name in SQL_TO_PYTHON}
        await cur.execute(
            "SELECT DISTINCT app.spellings(kind) FROM pg_type, LATERAL (VALUES (oid), (typarray)) AS own (kind)"
            " WHERE typname = ANY (%s) AND kind <> 0",
            [list(SERVED_TYPES)],
        )
        spellings = {spelling for (spelling,) in await cur.fetchall()}
        await cur.execute(
            r"SELECT regexp_replace(format_type(atttypid, atttypmod), '\(.*\)', '(n)') FROM pg_attribute"
            " WHERE attrelid = 'app.t'::regclass AND attnum > 0"
        )
        with_a_value = {spelling for (spelling,) in await cur.fetchall()}
    assert served_names.keys() == SERVED_TYPES
    assert set(served_names.values()) == SQL_TO_PYTHON.keys()
    assert {
        "interval hour to minute",
        "interval day to second(n)[]",
        "bpchar",
        "timestamp(n) with time zone",
    } <= spellings
    # An array of vectors is not served.
    assert spellings - with_a_value == {"vector[]", "vector(n)[]"}


async def test_every_type_reads_back_what_was_written_filled_and_null(filled):
    expected = {f"c{n}": value[-1] for n, value in enumerate(VALUES)}
    nulls = dict.fromkeys(filled)
    async with served() as call:
        assert await call("insert_app_t", params=[filled, {"c0": 5}]) == [{"id": 1}, {"id": 2}]
        first, second = await call("select_app_t", order_by=[{"field": "id"}])
        assert first == {"id": 1, **expected}
        assert second == {"id": 2, **nulls, "c0": 5}

        # An update writes them as an insert does, and null is SQL NULL for every type.
        assert await call("update_app_t", data=filled, where={"id": {"eq": 2}}) == 1
        assert await call("update_app_t", data=nulls, where={"id": {"eq": 1}}) == 1
        where = {name: {"is_null": True} for name in filled}
        assert await call("select_app_t", where=where) == [{"id": 1, **nulls}]
        assert await call("select_app_t", where={"id": {"eq": 2}}) == [{"id": 2, **expected}]


@pytest.mark.usefixtures("table_per_type")
async def test_every_type_is_found_updated_and_deleted_by_its_value_in_a_session_of_other_settings():
    wrong = []
    async with (
        database_set("timezone", "Asia/Jerusalem"),
        database_set("datestyle", "German, DMY"),
        served() as call,
    ):
        for n, (sql_type, given, *_) in enumerate(VALUES):
            await call(f"insert_app_t{n}", params=[{"v": given}])
            before = await stored(f"app.t{n}")
            ((returned,),) = [row.values() for row in await call(f"select_app_t{n}")]
            for operators, rows in (
                ({"eq": given}, 1),
                ({"eq": returned}, 1),
                ({"in": [returned]}, 1),
                ({"between": [returned, returned]}, 1),
                ({"ne": returned}, 0),
            ):
                found = len(await call(f"select_app_t{n}", where={"v": operators}))
                if found != rows:
                    wrong.append((sql_type, operators, found))
            changed = await call(f"update_app_t{n}", data={"v": returned}, where={"v": {"eq": returned}})
            if changed != 1 or await stored(f"app.t{n}") != before:
                wrong.append((sql_type, "update", returned, changed))
            if await call(f"delete_app_t{n}", where={"v": {"eq": given}}) != 1:
                wrong.append((sql_type, "delete", given))
    assert wrong == []


@pytest.mark.usefixtures("table_per_type")
async def test_every_type_can_be_ordered_by():
    async with served() as call:
        for n, (sql_type, given, *_) in enumerate(VALUES):
            await call(f"insert_app_t{n}", params=[{"v": given}, {"v": None}])
            for nulls, is_null in (("LAST", [False, True]), ("FIRST", [True, False])):
                rows = await call(f"select_app_t{n}", order_by=[{"field": "v", "nulls": nulls}])
                assert [row["v"] is None for row in rows] == is_null, sql_type


@pytest.mark.usefixtures("schema")
@pytest.mark.parametrize(
    ("sql_type", "key"),
    [
        ("bytea", "\\x89ff"),
        ("inet", "10.0.0.1"),
        ('app."EventStatus"', "In progress"),
        ("numeric", "NaN"),
        ("date", "infinity"),
        ("double precision", "NaN"),
        ("double precision", "-Infinity"),
        ("real", "Infinity"),
        ("real[]", ["NaN", 1.5]),
    ],
)
async def test_a_key_of_any_type_is_returned_by_the_insert_as_select_gives_it_and_filters_the_select(sql_type, key):
    await run_sql(f"CREATE TABLE app.t (key {sql_type} PRIMARY KEY)")
    async with served() as call:
        assert await call("insert_app_t", params=[{"key": key}]) == [{"key": key}]
        assert await call("select_app_t", where={"key": {"eq": key}}) == [{"key": key}]


@pytest.mark.usefixtures("schema")
async def test_a_composite_key_is_returned_by_the_insert_as_one_row():
    await run_sql("CREATE TABLE app.t (k double precision, n int, PRIMARY KEY (k, n))")
    rows = [{"k": "NaN", "n": 1}, {"k": "Infinity", "n": 1}, {"k": 1.5, "n": 1}]
    async with served() as call:
        assert await call("insert_app_t", params=rows) == rows
        assert await call("select_app_t", where={"k": {"eq": "NaN"}}) == rows[:1]


@pytest.mark.usefixtures("schema")
@pytest.mark.parametrize(
    ("sql_type", "value"),
    [
        ("date", "2024-01-02T03:04:05"),
        ("date", "10000-01-02 03:04:05"),
        ("date", "soon"),
        ("timestamptz", "tomorrow"),
        ("time", "2024-01-02 03:04:05"),
    ],
)
async def test_a_date_or_time_that_is_none_of_its_column_is_refused_by_the_tool(sql_type, value):
    await run_sql(f"CREATE TABLE app.t (id serial, at {sql_type})")
    async with served() as call:
        with pytest.raises(ToolError, match="validation error"):
            await call("insert_app_t", params=[{"at": value}])


@pytest.mark.usefixtures("schema")
@pytest.mark.parametrize(
    ("sql_type", "text", "midnight"),
    [
        ("timestamp", "2024-01-02T{}", "2024-01-03"),
        ("timestamptz", "2024-01-02T{}Z", "2024-01-03 00:00:00Z"),
        ("time", "{}", "24:00:00"),
        ("timetz", "{}+02:00", "24:00:00+02"),
    ],
)
async def test_a_time_of_seven_digits_is_on_every_verb_what_postgresql_reads(sql_type, text, midnight):
    rounded_up, rounded_down, last = (
        text.format(clock) for clock in ("03:04:05.1234567", "03:04:05.1234563", "23:59:59.9999999")
    )
    await run_sql(f"CREATE TABLE app.t (id int, v {sql_type})")
    async with cursor() as cur:
        await cur.execute("INSERT INTO app.t VALUES (1, %s), (2, %s)", [rounded_up, rounded_down])
    async with database_set("timezone", "America/New_York"), served() as call:

        async def found(**operators):
            return [row["id"] for row in await call("select_app_t", where={"v": operators}, order_by=[{"field": "id"}])]

        assert await found(eq=rounded_up) == [1]
        assert await found(gt=rounded_up) == []
        await call("insert_app_t", params=[{"id": 3, "v": last}])
        assert await call("update_app_t", data={"v": last}, where={"v": {"eq": rounded_down}}) == 1
        async with cursor() as cur:
            await cur.execute("SELECT id FROM app.t WHERE v = %s ORDER BY id", [midnight])
            assert await cur.fetchall() == [(2,), (3,)]
        (row,) = await call("select_app_t", where={"id": {"eq": 3}})
        assert await found(eq=row["v"]) == [2, 3]
        assert await call("delete_app_t", where={"v": {"eq": rounded_up}}) == 1
        assert await found(is_null=False) == [2, 3]


async def assert_every_verb_refuses(sql_type, value, message):
    """Give ``value`` for a column ``odd`` of the type to every verb: each fails in words that match ``message``."""
    await run_sql(f"CREATE TABLE app.t (id int, odd {sql_type})", "INSERT INTO app.t VALUES (1)")
    async with served() as call:
        for tool, arguments in (
            ("insert_app_t", {"params": [{"odd": value}]}),
            ("update_app_t", {"data": {"odd": value}, "where": {"id": {"eq": 1}}}),
            ("select_app_t", {"where": {"odd": {"eq": value}}}),
            ("select_app_t", {"where": {"odd": {"in": [value]}}}),
            ("update_app_t", {"data": {"id": 2}, "where": {"odd": {"ne": value}}}),
            ("delete_app_t", {"where": {"odd": {"eq": value}}}),
        ):
            with pytest.raises(ToolError, match=message):
                await call(tool, **arguments)
        assert await call("select_app_t") == [{"id": 1, "odd": None}]


@pytest.mark.usefixtures("schema")
@pytest.mark.parametrize(
    ("sql_type", "value", "reason"),
    [
        ("timestamp", "2024-03-05T10:00:00+05:00", "the column holds no time zone; give the value without an offset"),
        ("timestamp[]", ["2024-03-05T10:00:00Z"], "the column holds no time zone; give the value without an offset"),
        ("time", "10:00:00+05:00", "the column holds no time zone; give the value without an offset"),
        ("time[]", ["10:00:00Z"], "the column holds no time zone; give the value without an offset"),
        ("timestamptz", "20240101", "a number is no date or time"),
        ("timestamptz", 1704067200, "a number is no date or time"),
        ("timestamptz[]", ["20240101"], "a number is no date or time"),
        ("date", 1704067200, "a number is no date or time"),
        ("timestamp", 1704067200, "a number is no date or time"),
        ("time", 1030, "a number is no date or time"),
        ("timetz", 1030, "a number is no date or time"),
        ("timestamp", "2024-13-45", "Input should be a valid datetime"),
        ("int", 5.5, "Input should be a valid integer"),
        ("vector(3)", "[1,2,3]", "Input should be a valid list"),
    ],
)
async def test_every_verb_refuses_a_value_that_is_not_of_the_columns_type(sql_type, value, reason):
    await assert_every_verb_refuses(sql_type, value, rf"(?s)\bodd\b.*{reason}")


@pytest.mark.usefixtures("schema")
async def test_the_refusal_of_an_array_names_the_place_of_the_item_by_a_word():
    await run_sql("CREATE TABLE app.t (id int, odd int[])")
    refusal = r"\bodd\.1\.item\n +Input should be a valid integer"
    async with served() as call:
        with pytest.raises(ToolError, match=refusal):
            await call("insert_app_t", params=[{"odd": [1, "x"]}])
        with pytest.raises(ToolError, match=refusal):
            await call("update_app_t", data={"odd": [1, "x"]}, where={"id": {"eq": 1}})


@pytest.mark.usefixtures("schema")
@pytest.mark.parametrize(
    ("sql_type", "value", "reason"),
    [
        ("real", "1e400", '"1e400" is out of range for type real'),
        ("double precision", "1e400", '"1e400" is out of range for type double precision'),
        ("double precision", "1e-400", '"1e-400" is out of range for type double precision'),
        ("float8[]", ["1e400"], '"1e400" is out of range for type double precision'),
        ("integer", True, 'invalid input syntax for type integer: "true"'),
        ("integer", "1.0", 'invalid input syntax for type integer: "1.0"'),
        ("real", True, 'invalid input syntax for type real: "true"'),
        ("boolean", 1.0, 'invalid input syntax for type boolean: "1.0"'),
    ],
)
async def test_every_verb_passes_on_what_postgresql_refuses(sql_type, value, reason):
    await assert_every_verb_refuses(sql_type, value, reason)


@pytest.mark.usefixtures("schema")
@pytest.mark.parametrize("sql_type", ["vector(2)[]", "money", '"char"', "name", "app.short", "app.short[]"])
async def test_a_column_of_a_type_that_is_not_served_stops_the_start_by_its_name(sql_type):
    await run_sql(f"CREATE TABLE app.t (id int, odd {sql_type})")
    with pytest.raises(ValueError, match=r"Column 'odd' of table 'app\.t'.*Unsupported PostgreSQL type"):
        async with served():
            pass


@pytest.mark.usefixtures("schema")
async def test_a_column_may_have_the_name_of_a_type_or_of_a_member_of_a_model():
    names = [
        "uuid",
        "datetime",
        "bytes",
        "Any",
        "Optional",
        "List",
        "Decimal",
        "Numeric",
        "Array",
        "Field",
        "BaseModel",
    ]
    names += ["model_config", "model_dump", "model_fields", "schema", "json", "copy", "column_uuid", "row", "self"]
    columns = ", ".join(f'"{name}" uuid' for name in names)
    await run_sql(f"CREATE TABLE app.t (id serial PRIMARY KEY, {columns}, at timestamptz, n numeric, a int[])")
    given = dict.fromkeys(names, "6d2f6a2e-3d8e-4e0b-9a52-1f6f2b7f7c11")
    given |= {"at": "2024-01-02T03:04:05Z", "n": "1", "a": [1]}
    async with served() as call:
        assert await call("insert_app_t", params=[given]) == [{"id": 1}]
        assert await call("update_app_t", data=given, where={"model_dump": {"is_null": False}}) == 1
        assert await call("select_app_t") == [{"id": 1, **given}]


@pytest.mark.usefixtures("schema")
async def test_tables_whose_names_differ_in_an_underscore_or_in_case_keep_their_own_columns():
    await run_sql(
        "CREATE TABLE app.log1 (a text)", "CREATE TABLE app.log_1 (b text)", 'CREATE TABLE app."Log1" (c text)'
    )
    async with served() as call:
        for table, column in (("log1", "a"), ("log_1", "b"), ("Log1", "c")):
            await call(f"insert_app_{table}", params=[{column: "x"}])
        for table, column in (("log1", "a"), ("log_1", "b"), ("Log1", "c")):
            assert await call(f"select_app_{table}") == [{column: "x"}]


@pytest.mark.usefixtures("schema")
async def test_a_column_only_the_database_writes_is_no_input():
    await run_sql(
        "CREATE TABLE app.t (key int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, n int,"
        " dbl int GENERATED ALWAYS AS (n * 2) STORED)"
    )
    async with served() as call:
        assert await call("insert_app_t", params=[{"n": 2}]) == [{"key": 1}]
        assert await call("update_app_t", data={"n": 3}, where={"dbl": {"eq": 4}}) == 1
        assert await call("select_app_t") == [{"key": 1, "n": 3, "dbl": 6}]
        for column in ("key", "dbl"):
            # The tool's own refusal: PostgreSQL would name the column too.
            refusal = rf"{column}\n +Extra inputs are not permitted"
            with pytest.raises(ToolError, match=refusal):
                await call("insert_app_t", params=[{"n": 1, column: 5}])
            with pytest.raises(ToolError, match=refusal):
                await call("update_app_t", data={"n": 1, column: 5}, where={"n": {"eq": 3}})


@pytest.mark.usefixtures("schema")
async def test_an_id_the_database_does_not_fill_is_asked_for():
    await run_sql("CREATE TABLE app.t (id text PRIMARY KEY, n text)", "CREATE TABLE app.s (id serial, n text)")
    async with served() as call:
        assert await call("insert_app_t", params=[{"id": "k1", "n": "x"}]) == [{"id": "k1"}]
        assert await call("insert_app_s", params=[{"n": "x"}]) == 1


@pytest.mark.usefixtures("schema")
async def test_a_name_with_a_leading_underscore_or_of_a_keyword_works_on_every_verb_and_in_a_join():
    await run_sql(
        "DROP SCHEMA IF EXISTS _s CASCADE",
        "CREATE SCHEMA _s",
        'CREATE TABLE _s._raw (_id int PRIMARY KEY, "from" text, class text, "import" text, _ text, __x text)',
        'CREATE TABLE _s."import" ("in" int PRIMARY KEY, _id int REFERENCES _s._raw)',
    )
    row = {"_id": 1, "from": "a", "class": "b", "import": "c", "_": "d", "__x": "e"}
    async with served(select_joined=[["_s.import", "_s._raw"]]) as call:
        assert await call("insert__s__raw", params=[row]) == [{"_id": 1}]
        assert await call("insert__s_import", params=[{"in": 5, "_id": 1}]) == [{"in": 5}]
        for name, value in row.items():
            found = await call("select__s__raw", where={name: {"eq": value}}, order_by=[{"field": name}])
            assert found == [row], name
            joined = f"_s__raw_{name}"
            (both,) = await call(
                "select_joined__s_import__raw", where={joined: {"eq": value}}, order_by=[{"field": joined}]
            )
            assert both == {"_s_import_in": 5, "_s_import__id": 1} | {f"_s__raw_{key}": row[key] for key in row}
        for name in row.keys() - {"_id"}:
            assert await call("update__s__raw", data={name: "new"}, where={name: {"eq": row[name]}}) == 1
            assert await call("select__s__raw", where={name: {"eq": "new"}}) != []
        assert await call("delete__s_import", where={"in": {"eq": 5}}) == 1
        assert await call("delete__s__raw", where={"class": {"eq": "new"}, "from": {"eq": "new"}}) == 1


@pytest.mark.usefixtures("schema")
async def test_an_enum_with_the_name_of_the_vector_type_is_bound_as_an_enum():
    await run_sql("CREATE TYPE app.vector AS ENUM ('network', 'host')")
    async with database_set("search_path", "app", "public"):
        await run_sql("CREATE TABLE app.t (one app.vector, many app.vector[])")
        async with served() as call:
            assert await call("insert_app_t", params=[{"one": "network", "many": ["network", None]}]) == 1
            assert await call("update_app_t", data={"one": "host"}, where={"one": {"eq": "network"}}) == 1
            assert await call("select_app_t", where={"many": {"eq": ["network", None]}}) == [
                {"one": "host", "many": ["network", None]}
            ]
