"""Every door of the server carries the guard the documentation promises for it.

The doors are derived: the tools are the ones the loader's own generators register for a sample schema, the names are
the ones introspection hands to those generators, and the connections and error handlers are read from the source.
"""

import ast
import re
from collections import Counter
from collections.abc import Iterator
from contextlib import asynccontextmanager

import pytest
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from package_source import source_modules
from schema_builders import col, column_row, schema, table
from tai42_mcp_dynamic_postgres.core import app
from tai42_mcp_dynamic_postgres.database import connection
from tai42_mcp_dynamic_postgres.gen import loader
from tai42_mcp_dynamic_postgres.gen.schema.introspect import introspect_schema

# Two tables, a foreign key between them, and a view.
SAMPLE_SCHEMA = schema(
    table("public.orgs", [col("id", "int"), col("name", "str")], pk=["id"]),
    table("public.users", [col("id", "int"), col("name", "str"), col("org_id", "int")], pk=["id"]),
    table("public.recent", [col("id", "int"), col("name", "str")], kind="v"),
)
FOREIGN_KEYS = [("public.users", ["org_id"], "public.orgs", ["id"])]

# A value for each required tool parameter.
ARGUMENTS = {"data": {"name": "x"}, "params": [{"id": 1, "name": "x", "org_id": 1}]}

# The error handlers that are right to go on, each with its reason.
GOES_ON_BY_DESIGN = {
    "cli/main.py main: except KeyboardInterrupt: os._exit(INTERRUPTED)": (
        "It does not go on: the process ends there, with the exit code of an interrupt."
    ),
    "cli/main.py main: except asyncio.CancelledError: os._exit(0)": (
        "It does not go on: SIGTERM asked the process to end, and it ends there."
    ),
    "database/connection.py get_async_connection: except Exception: "
    "logger.exception('Failed to reset autocommit before returning connection to the pool')": (
        "The reset fails only on a connection that is broken or still busy, and the pool discards either when it is "
        "returned. The read is over by then; raising would hide the read's own error and skip the return."
    ),
    "database/text_types.py load: except DataError: return super().load(data)": (
        "Nothing is lost: the caller gets the value whole, as PostgreSQL's text, and the field's type names that text."
    ),
    "gen/schema/column_types.py _not_a_number: except ValueError: return value": (
        "The error is the answer: the text is no number, and the column's type then takes or refuses it."
    ),
}


class Database:
    """Stands in for the pool, its connections and their cursors; records each statement and answers from ``rows``."""

    def __init__(self):
        self.statements = []
        self.rows = []
        self.rowcount = 0

    @asynccontextmanager
    async def connection(self):
        yield self

    @asynccontextmanager
    async def cursor(self, **_options):
        yield self

    async def getconn(self):
        return self

    async def putconn(self, _conn):
        pass

    async def set_autocommit(self, _value):
        pass

    async def execute(self, query, _params=None):
        self.statements.append(query if isinstance(query, str) else query.as_string(None))

    async def fetchall(self):
        return self.rows.pop(0) if self.rows else []


@pytest.fixture
def database(monkeypatch):
    fake = Database()
    monkeypatch.setattr(connection, "_pool", fake)
    return fake


@pytest.fixture
def server(monkeypatch):
    """Return a function that serves the tools of the loader's generators and gives them by name."""

    async def serve(*, readonly=False):
        served = FastMCP()
        monkeypatch.setattr(app, "mcp_app", served)
        generators = loader._build_generators(
            readonly, False, None, None, None, None, [["public.users", "public.orgs"]]
        )
        for generator in generators:
            code = "".join(generator.generate_tools(SAMPLE_SCHEMA, FOREIGN_KEYS))
            exec(code, {"__name__": generator.module_name})
        return {tool.name: tool for tool in await served.list_tools()}

    return serve


def required_arguments(tool):
    return {name: ARGUMENTS[name] for name in tool.parameters.get("required", [])}


async def refusal(tool, **arguments):
    """Return what ``tool`` raises for ``arguments``, or an empty string when it runs."""
    try:
        await app.mcp_app.call_tool(tool.name, required_arguments(tool) | arguments)
    except ToolError as error:
        return str(error)
    return ""


@pytest.mark.parametrize(
    ("parameter", "value", "message"),
    [
        ("where", {"nope": {"eq": 1}}, "Unknown filter field 'nope'"),
        ("order_by", [{"field": "nope"}], "Unknown order_by field 'nope'"),
    ],
)
async def test_every_tool_refuses_a_field_that_is_no_column(server, database, parameter, value, message):
    tools = await server()
    doors = [tool for tool in tools.values() if parameter in tool.parameters["properties"]]
    assert doors
    unguarded = [tool.name for tool in doors if message not in await refusal(tool, **{parameter: value})]
    assert unguarded == []
    assert database.statements == []


async def test_every_filtered_write_refuses_to_run_without_a_filter(server, database):
    readers = await server(readonly=True)
    tools = await server()
    doors = [tool for name, tool in tools.items() if name not in readers and "where" in tool.parameters["properties"]]
    assert doors
    unguarded = [tool.name for tool in doors if "without a WHERE filter" not in await refusal(tool)]
    assert unguarded == []
    assert database.statements == []


async def test_every_readonly_tool_runs_one_select(server, database):
    doors = await server(readonly=True)
    assert doors
    for tool in doors.values():
        assert await refusal(tool) == ""
    assert len(database.statements) == len(doors)
    assert [statement for statement in database.statements if not statement.startswith("SELECT ")] == []


async def test_every_name_introspection_returns_is_a_safe_identifier(database):
    columns = [
        column_row("app", "users", "id", "integer", notnull=True, has_default=True),
        column_row("app", "users", "team", "integer"),
        column_row("shared", "teams", "code", "integer"),
        # In no key: only the column rows carry the names of this table.
        column_row("audit", "entries", "note", "text"),
    ]
    keys = [("app", "users", "id")]
    foreign_keys = [("users_team", "app", "users", "team", "shared", "teams", "code")]
    catalog = [columns, keys, foreign_keys]

    database.rows = list(catalog)
    tables, relations = await introspect_schema()
    doors = {name for info in tables.values() for name in (info.schema, info.name, *info.primary_key)}
    doors |= {column.name for info in tables.values() for column in info.columns}
    for source, source_columns, target, target_columns in relations:
        doors |= {*source.split("."), *source_columns, *target.split("."), *target_columns}
    assert doors

    for door in doors:
        database.rows = [
            [tuple("not safe" if value == door else value for value in row) for row in rows] for rows in catalog
        ]
        with pytest.raises(ValueError, match="'not safe'"):
            await introspect_schema()


def nodes_within[Node: ast.AST](
    node: ast.AST, *kinds: type[Node], function: str = "<module>"
) -> Iterator[tuple[str, Node]]:
    """Yield each node of ``kinds`` under ``node`` with the name of the function around it."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, kinds):
            yield function, child
        inner = child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else function
        yield from nodes_within(child, *kinds, function=inner)


def source_doors(doors_of):
    """Yield the place, as ``<module> <function>``, and the rest of each door ``doors_of`` finds in the package."""
    for path, tree in source_modules():
        for function, *door in doors_of(tree):
            yield f"{path} {function}", *door


def references(tree, pattern):
    """Yield each use in ``tree``, annotations aside, of a name that matches ``pattern``.

    A use is the name of the function around it, its node, and the call that calls it, or None where nothing does. An
    import alias counts as the name it stands for. An annotation names a type: it opens, exits and suppresses nothing.
    """
    aliases = {}
    annotations = set()
    calls = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            aliases |= {name.asname: name.name for name in node.names if name.asname}
        elif isinstance(node, ast.Call):
            called = node.func.value if isinstance(node.func, ast.Subscript) else node.func
            calls[called] = node
        for annotation in (getattr(node, "annotation", None), getattr(node, "returns", None)):
            annotations |= set(ast.walk(annotation)) if annotation else set()
    for function, node in nodes_within(tree, ast.Name, ast.Attribute):
        name = node.attr if isinstance(node, ast.Attribute) else aliases.get(node.id, node.id)
        if re.fullmatch(pattern, name) and node not in annotations:
            yield function, node, calls.get(node)


def opened_connections(tree):
    """Yield the function, the text and the ``conninfo`` of each use in ``tree`` of what opens a connection.

    What names an opener without calling it has no ``conninfo``: where it is called is not known.
    """
    for function, node, call in references(tree, r"connect|\w*ConnectionPool"):
        given = [ast.unparse(keyword.value) for keyword in call.keywords if keyword.arg == "conninfo"] if call else []
        yield function, ast.unparse(node), "".join(given)


@pytest.mark.parametrize(
    ("source", "conninfo"),
    [
        ("AsyncConnectionPool(conninfo=_build_conninfo())", "_build_conninfo()"),
        ("AsyncConnectionPool[AsyncConnection[Any]](conninfo=_build_conninfo())", "_build_conninfo()"),
        ("AsyncConnection[Any].connect('host=x')", ""),
        ("from psycopg import connect\nconnect('host=x')", ""),
        ("from psycopg import connect as dial\ndial('host=x')", ""),
        ("dial = psycopg.connect", ""),
        ("class Pool(AsyncConnectionPool): ...", ""),
    ],
)
def test_a_connection_is_seen_however_it_is_opened(source, conninfo):
    assert [given for _, _, given in opened_connections(ast.parse(source))] == [conninfo]


def test_every_connection_opened_carries_the_statement_timeout():
    doors = list(source_doors(opened_connections))
    assert doors
    assert [f"{place}: {opener}" for place, opener, given in doors if given != "_build_conninfo()"] == []


def jumps_out_of(statements):
    """Yield each ``return``, ``break`` and ``continue`` that leaves ``statements``."""
    for node in statements:
        if isinstance(node, ast.Return | ast.Break | ast.Continue):
            yield node
        elif not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            loop = isinstance(node, ast.For | ast.AsyncFor | ast.While)
            yield from (
                way for way in jumps_out_of(ast.iter_child_nodes(node)) if not loop or isinstance(way, ast.Return)
            )


def swallowing_statement(handler, *, gives_exit_code):
    """Return the statement by which ``handler`` goes on without surfacing the error, or None.

    A handler surfaces the error by raising, or by returning a failure exit code where its function gives one.
    """
    for way in [*jumps_out_of(handler.body), handler.body[-1]]:
        returned = way.value.value if isinstance(way, ast.Return) and isinstance(way.value, ast.Constant) else None
        fails = gives_exit_code and type(returned) is int and returned != 0
        if not fails and not isinstance(way, ast.Raise):
            return way
    return None


def handled_errors(tree):
    """Yield the function, the line and, where the error does not surface, the text of each error handler in ``tree``.

    A function gives an exit code when its call stands inside the call that exits the process.
    """
    exits = [call for _, _, call in references(tree, "exit|SystemExit") if call]
    exit_codes = {ast.unparse(node.func) for call in exits for node in ast.walk(call) if isinstance(node, ast.Call)}
    for function, handler in nodes_within(tree, ast.ExceptHandler):
        way = swallowing_statement(handler, gives_exit_code=function in exit_codes)
        caught = ast.unparse(handler.type) if handler.type else ""
        yield function, handler.lineno, f"except {caught}: {ast.unparse(way)}" if way else None
    for function, node, call in references(tree, "suppress"):
        yield function, node.lineno, ast.unparse(call or node)


@pytest.mark.parametrize(
    ("body", "swallowed"),
    [
        ("raise", None),
        ("return 1", None),
        ("return 0", "return 0"),
        ("return True", "return True"),
        ("return None", "return None"),
        ("log()", "log()"),
        ("if quiet: return 0\n        raise", "return 0"),
        ("for step in steps: break\n        raise", None),
    ],
)
def test_only_a_raise_or_a_failure_exit_code_surfaces_an_error(body, swallowed):
    door = f"def door():\n    try:\n        run()\n    except OSError:\n        {body}\n"
    entry = swallowed and f"except OSError: {swallowed}"
    assert list(handled_errors(ast.parse(f"{door}sys.exit(run(door()))"))) == [("door", 4, entry)]


@pytest.mark.parametrize(
    ("source", "swallowed"),
    [
        ("def count():\n    try: run()\n    except OSError: return 1", "except OSError: return 1"),
        (
            "for step in steps:\n    try: run()\n    except OSError:\n        if quiet: continue\n        raise",
            "except OSError: continue",
        ),
        ("with contextlib.suppress(OSError): run()", "contextlib.suppress(OSError)"),
        ("from contextlib import suppress as quiet\nwith quiet(OSError): run()", "quiet(OSError)"),
    ],
)
def test_an_error_that_does_not_surface_is_seen(source, swallowed):
    assert [entry for _, _, entry in handled_errors(ast.parse(source))] == [swallowed]


def numbered(found):
    """Return each text of ``found`` (text, place) as a one-line entry with its place; a repeated text is numbered."""
    entries = {}
    repeats = Counter()
    for text, place in found:
        entry = " ".join(text.split())
        repeats[entry] += 1
        entries[f"{entry} #{repeats[entry]}" if repeats[entry] > 1 else entry] = place
    return entries


def test_a_repeated_text_is_an_entry_of_its_own():
    found = [("raise\n  x", "line 1"), ("raise x", "line 5"), ("raise y", "line 7"), ("raise x", "line 9")]
    assert numbered(found) == {"raise x": "line 1", "raise x #2": "line 5", "raise y": "line 7", "raise x #3": "line 9"}


def test_every_error_handler_surfaces_the_error_or_is_stated():
    doors = list(source_doors(handled_errors))
    assert doors
    swallowed = numbered((f"{place}: {text}", f"line {line}") for place, line, text in doors if text is not None)
    assert GOES_ON_BY_DESIGN.keys() - swallowed.keys() == set(), "stated, but it stands no more"
    unstated = [f"{entry}  ({place})" for entry, place in sorted(swallowed.items()) if entry not in GOES_ON_BY_DESIGN]
    assert not unstated, "\n".join(unstated)
