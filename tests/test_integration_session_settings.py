"""What a select answers when the database, or the role, sets how PostgreSQL writes its values."""

import pytest

from served_tools import database_set, run_sql, served, stored

pytestmark = pytest.mark.integration


@pytest.fixture
async def table(db):
    """Return a function that makes the table ``app.t`` with a column ``v`` that holds the value of an SQL literal."""

    async def make(sql_type, literal):
        await run_sql(
            "DROP SCHEMA IF EXISTS app CASCADE",
            "CREATE SCHEMA app",
            f"CREATE TABLE app.t (id int PRIMARY KEY, v {sql_type} DEFAULT {literal})",
            "INSERT INTO app.t VALUES (1)",
        )

    return make


async def answered_and_usable(answer):
    """Assert that a select gives ``answer``, that it finds its row, and that writing it back changes nothing."""
    before = await stored()
    async with served() as call:
        assert await call("select_app_t") == [{"id": 1, "v": answer}]
        for operators in ({"eq": answer}, {"in": [answer]}, {"gte": answer, "lte": answer}):
            assert await call("select_app_t", where={"v": operators}) == [{"id": 1, "v": answer}], operators
        assert await call("update_app_t", data={"v": answer}, where={"id": {"eq": 1}}) == 1
    assert await stored() == before


@pytest.mark.parametrize("style", ["SQL, DMY", "German", "Postgres, MDY"])
@pytest.mark.parametrize(
    ("sql_type", "literal", "answer"),
    [
        ("date", "'2024-02-03'", "2024-02-03"),
        ("date", "'0044-03-15 BC'", "0044-03-15 BC"),
        ("timestamp", "'2024-02-03 04:05:06'", "2024-02-03T04:05:06"),
        ("timestamp", "'0044-03-15 12:30:00 BC'", "0044-03-15 12:30:00 BC"),
        ("timestamptz", "'2024-02-03 04:05:06+00'", "2024-02-03T04:05:06Z"),
        ("timestamptz", "'10000-01-02 00:00:00+00'", "10000-01-02 00:00:00+00"),
        ("timestamptz[]", "ARRAY['2024-02-03 04:05:06+00', 'infinity']::timestamptz[]", None),
        ("timetz", "'04:05:06+02'", "04:05:06+02:00"),
    ],
)
async def test_a_date_reads_the_same_whatever_datestyle_the_database_sets(table, style, sql_type, literal, answer):
    await table(sql_type, literal)
    async with database_set("datestyle", style):
        await answered_and_usable(answer or ["2024-02-03T04:05:06Z", "infinity"])


@pytest.mark.parametrize(
    ("setting", "sql_type", "literal", "answer"),
    [
        (("extra_float_digits", "0"), "double precision", "0.1::float8 + 0.2", 0.30000000000000004),
        (("extra_float_digits", "0"), "real", "1.0 / 3", 0.33333334),
        (("extra_float_digits", "-15"), "float8[]", "ARRAY[1.0 / 3]", [0.3333333333333333]),
        (("array_nulls", "off"), "text[]", "ARRAY['a', NULL, 'NULL']", ["a", None, "NULL"]),
        (("client_encoding", "LATIN1"), "text", "'a\u6f22'", "a\u6f22"),
        (("client_encoding", "SQL_ASCII"), "text", "'a\u6f22'", "a\u6f22"),
        (("intervalstyle", "sql_standard"), "interval", "'-1 day 02:03:04'", "+0-0 -1 +2:03:04"),
        (("bytea_output", "escape"), "bytea", r"'\x5c6100ff'", r"\\a\000\377"),
    ],
)
async def test_a_value_is_read_whole_whatever_else_the_database_sets(table, setting, sql_type, literal, answer):
    await table(sql_type, literal)
    async with database_set(*setting):
        await answered_and_usable(answer)


@pytest.mark.parametrize(
    ("zone", "sql_type", "literal", "answer"),
    [
        ("Africa/Monrovia", "timestamptz", "'1935-06-01 12:00:00+00'", "1935-06-01 11:15:30-00:44:30"),
        ("Africa/Monrovia", "timestamptz(3)", "'1935-06-01 12:00:00.25+00'", "1935-06-01 11:15:30.250000-00:44:30"),
        ("Asia/Kolkata", "timestamptz", "'1900-06-01 12:00:00+00'", "1900-06-01 17:21:10+05:21:10"),
        ("Asia/Kolkata", "timestamptz", "'2024-02-03 04:05:06+00'", "2024-02-03T09:35:06+05:30"),
        ("Europe/Berlin", "timestamptz", "'2024-10-27 01:30:00+00'", "2024-10-27T02:30:00+01:00"),
        (
            "Africa/Monrovia",
            "timestamptz[]",
            "ARRAY['1935-06-01 12:00:00+00', NULL, '2024-02-03 04:05:06+00']::timestamptz[]",
            ["1935-06-01 11:15:30-00:44:30", None, "2024-02-03T04:05:06Z"],
        ),
        ("UTC", "timetz", "'12:00:00+00:44:30'", "12:00:00+00:44:30"),
        ("UTC", "timetz[]", "ARRAY['12:00:00.5-00:44:30']::timetz[]", ["12:00:00.500000-00:44:30"]),
    ],
)
async def test_a_time_is_the_moment_stored_whatever_time_zone_the_database_sets(table, zone, sql_type, literal, answer):
    await table(sql_type, literal)
    async with database_set("timezone", zone):
        await answered_and_usable(answer)


@pytest.mark.usefixtures("db")
@pytest.mark.parametrize(
    ("sql_type", "given", "answer"),
    [
        ("timestamptz", "1935-06-01T12:00:00Z", "1935-06-01 11:15:30-00:44:30"),
        ("timetz", "12:00:00+00:44:30", "12:00:00+00:44:30"),
    ],
)
async def test_every_verb_takes_the_time_that_an_insert_or_a_select_returned(sql_type, given, answer):
    await run_sql(
        "DROP SCHEMA IF EXISTS app CASCADE", "CREATE SCHEMA app", f"CREATE TABLE app.t (at {sql_type} PRIMARY KEY)"
    )
    async with database_set("timezone", "Africa/Monrovia"), served() as call:
        assert await call("insert_app_t", params=[{"at": given}]) == [{"at": answer}]
        before = await stored()
        where = {"at": {"eq": answer}}
        assert await call("select_app_t", where=where) == [{"at": answer}]
        assert await call("update_app_t", data={"at": answer}, where=where) == 1
        assert await call("delete_app_t", where=where) == 1
        assert await call("insert_app_t", params=[{"at": answer}]) == [{"at": answer}]
        assert await stored() == before
