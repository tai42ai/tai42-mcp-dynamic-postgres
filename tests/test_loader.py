"""Unit tests for the dynamic tool loader: the folder a start generates into,
importing the tool files, select-joined and schema name-collision guards,
deregistering stale tools on reload, and partial-tool tracking on a mid-import
raise. The schema introspection is stubbed.
"""

import sys

import pytest
from fastmcp import FastMCP

from schema_builders import col, schema, table, users_and_orgs
from tai42_mcp_dynamic_postgres import tools
from tai42_mcp_dynamic_postgres.core import app as app_mod
from tai42_mcp_dynamic_postgres.gen import loader as loader_mod
from tai42_mcp_dynamic_postgres.gen.builders.select_gen import SelectGen
from tai42_mcp_dynamic_postgres.gen.folder import write_whole

TOOL_MODULES = ("select_joined_tools", "select_tools", "insert_tools", "update_tools", "delete_tools")
USERS = schema(
    table("public.users", [col("id", "int", has_default=True), col("name", "Optional[str]")], pk=["id"]),
)


@pytest.fixture
def load(monkeypatch):
    """Return a function that runs the loader on a schema, by default one users table, onto an app of the test's own."""
    monkeypatch.setattr(loader_mod, "_registered_tools", {})
    monkeypatch.setattr(app_mod, "mcp_app", FastMCP())

    async def run(*, tables=USERS, fks=(), **choices):
        async def introspected():
            return tables, list(fks)

        monkeypatch.setattr(loader_mod, "introspect_schema", introspected)
        await loader_mod.load_dynamic_tools(**choices)

    yield run
    for name in TOOL_MODULES:
        sys.modules.pop(f"{tools.__name__}.{name}", None)


async def live_names():
    return {tool.name for tool in await app_mod.mcp_app.local_provider.list_tools()}


async def test_loader_generates_and_imports_all_tools(load, tmp_path):
    await load()
    assert {path.name for path in tmp_path.glob("*/*")} == {f"{name}.py" for name in TOOL_MODULES}
    assert await live_names() == {f"{verb}_public_users" for verb in ("select", "insert", "update", "delete")}


async def test_a_start_without_a_tool_warns_of_the_database_and_the_role(load, caplog):
    await load()
    assert caplog.messages == []
    await load(tables={})
    (warning,) = caplog.messages
    assert "'test_user'" in warning
    assert "'test_db'" in warning
    assert warning.endswith(" A foreign table, and the tables and views an extension brings, get no tool.")


async def test_a_column_to_leave_out_that_no_table_has_is_named_in_one_warning(load, caplog):
    tables, fks = users_and_orgs()
    await load(
        tables=tables,
        fks=fks,
        select_joined=[["public.users", "public.orgs"]],
        ignore_select_columns=["org_id", "orgid"],
        ignore_insert_columns=["orgid"],
        ignore_select_joined_columns=["nmae"],
    )
    (warning,) = caplog.messages
    assert warning == (
        "No table that gets a tool has a column of this name that the connected role (PG_USER) may use, so nothing is "
        "left out: --ignore-select-joined-column nmae, --ignore-select-column orgid, --ignore-insert-column orgid"
    )


async def test_the_id_left_out_of_updates_by_default_is_not_missed(load, caplog):
    await load(tables=schema(table("public.log", [col("n", "int")])), ignore_update_columns=["id"])
    assert caplog.messages == []


async def test_no_file_of_the_tools_folder_is_touched_but_the_generated_ones(load, tmp_path):
    own = [tmp_path / name for name in ("mytools.py", "tools.py", "insert_tools.py")]
    for path in own:
        path.write_text("# the user's own")
    await load()
    await load(readonly=True)
    assert [path.read_text() for path in own] == ["# the user's own"] * len(own)


CHOICES = [
    {"readonly": True},
    {"allow_unfiltered": True},
    {"ignore_insert_columns": ["name"]},
    {"ignore_select_columns": ["name"]},
    {"ignore_update_columns": ["name"]},
    {"ignore_select_joined_columns": ["name"]},
    {"select_joined": [["public.users", "public.orgs"]]},
]


@pytest.mark.parametrize("other", CHOICES, ids=lambda choice: next(iter(choice)))
async def test_a_start_with_another_choice_has_a_folder_of_its_own(load, tmp_path, other):
    tables, fks = users_and_orgs()
    await load(tables=tables, fks=fks)
    await load(tables=tables, fks=fks, **other)
    await load(tables=tables, fks=fks)
    assert len(list(tmp_path.iterdir())) == 2


@pytest.mark.parametrize("name", ["PG_HOST", "PG_PORT", "PG_DB", "PG_USER"])
async def test_a_server_of_another_database_or_role_has_a_folder_of_its_own(load, tmp_path, set_settings, name):
    await load()
    set_settings(**{name: "6543"})
    await load()
    assert len(list(tmp_path.iterdir())) == 2


async def test_another_version_has_a_folder_of_its_own_and_another_password_has_not(
    load, tmp_path, set_settings, monkeypatch
):
    await load()
    set_settings(PG_PASSWORD="another")
    await load()
    assert len(list(tmp_path.iterdir())) == 1
    monkeypatch.setattr("tai42_mcp_dynamic_postgres.gen.folder.version", lambda _name: "0.0.0")
    await load()
    assert len(list(tmp_path.iterdir())) == 2


async def test_a_file_is_used_again_only_by_a_start_with_the_same_choices(load, tmp_path):
    await load(allow_unfiltered=True)
    (written,) = tmp_path.glob("*/delete_tools.py")
    written.write_text(written.read_text().replace("delete_public_users", "delete_kept"))

    await load(allow_unfiltered=True, overwrite=False)
    assert "delete_kept" in await live_names()

    await load(overwrite=False)
    assert "delete_kept" not in await live_names()
    (guarded,) = set(tmp_path.glob("*/delete_tools.py")) - {written}
    assert "allow_unfiltered=False" in guarded.read_text()


async def test_a_file_written_again_in_the_same_second_at_the_same_length_is_served_as_it_is_now(load):
    for name in ("aa", "bb"):
        await load(tables=schema(table(f"public.{name}", [col("id", "int")])))
        assert await live_names() == {f"{verb}_public_{name}" for verb in ("select", "insert", "update", "delete")}


def test_a_file_that_cannot_be_written_whole_stays_as_it_was(tmp_path):
    path = tmp_path / "select_tools.py"
    write_whole(path, "whole")
    with pytest.raises(UnicodeEncodeError):
        write_whole(path, "half \ud800")
    assert path.read_text() == "whole"
    assert list(tmp_path.iterdir()) == [path]


async def test_loader_select_joined_name_collision_raises(load):
    # Two distinct --select-joined groups whose derived names flatten to the same
    # tool/model name must raise, not let FastMCP silently overwrite one join tool.

    # "a" + "b_c" and "a_b" + "c" both flatten to select_joined_public_a_b_c.
    tables = schema(
        table("public.a", [col("id", "int", has_default=True)], pk=["id"]),
        table("public.b_c", [col("id", "int", has_default=True)], pk=["id"]),
        table("public.a_b", [col("id", "int", has_default=True)], pk=["id"]),
        table("public.c", [col("id", "int", has_default=True)], pk=["id"]),
    )

    with pytest.raises(ValueError, match=r"Select-joined name collision.*schema of a group's first table"):
        await load(readonly=True, tables=tables, select_joined=[["public.a", "public.b_c"], ["public.a_b", "public.c"]])


async def test_loader_select_joined_duplicate_group_raises(load):
    # An exact duplicate group also collides on the derived name and must raise.
    tables, fks = users_and_orgs()
    group = ["public.users", "public.orgs"]
    with pytest.raises(ValueError, match="Select-joined name collision"):
        await load(readonly=True, tables=tables, fks=fks, select_joined=[group, group])


async def test_loader_select_joined_distinct_groups_generate(load, tmp_path):
    # Non-colliding groups still generate a join tool file without error.
    tables, fks = users_and_orgs()
    teams = table("public.teams", [col("id", "int", has_default=True), col("org_id", "Optional[int]")], pk=["id"])
    await load(
        readonly=True,
        tables=tables | schema(teams),
        fks=[*fks, ("public.teams", ["org_id"], "public.orgs", ["id"])],
        select_joined=[["public.users", "public.orgs"], ["public.teams", "public.orgs"]],
    )
    code = next(tmp_path.glob("*/select_joined_tools.py")).read_text()
    assert "async def select_joined_public_users_orgs" in code
    assert "async def select_joined_public_teams_orgs" in code


async def test_loader_deregisters_write_tools_on_readonly_reload(load):
    # A second load in the same process (e.g. an embedding host reloading in
    # --readonly) must remove the previously-registered write tools from the app,
    # not merely leave their files alone.
    await load(readonly=False)
    names = await live_names()
    assert "insert_public_users" in names
    assert "update_public_users" in names
    assert "delete_public_users" in names
    assert "select_public_users" in names

    await load(readonly=True)
    names = await live_names()
    assert not any(n.startswith(("insert_", "update_", "delete_")) for n in names)
    assert "select_public_users" in names


async def test_loader_tracks_partial_tools_when_reload_raises(load, monkeypatch):
    # A module that registers some @mcp_app.tool decorators then raises mid-import
    # leaves live tools; _registered_tools must record them so a later run can
    # deregister them, not leak an untracked write tool.

    # Make the select_tools module register one tool and then raise mid-import.
    def boom_generate_file(self, folder, tables, fks):
        (folder / self.file_name).write_text(
            "from tai42_mcp_dynamic_postgres.core.app import mcp_app\n"
            "\n"
            "@mcp_app.tool\n"
            "def partial_tool_select():\n"
            "    return None\n"
            "\n"
            "raise RuntimeError('boom mid select_tools import')\n"
        )

    monkeypatch.setattr(SelectGen, "generate_file", boom_generate_file)

    with pytest.raises(RuntimeError, match="boom mid select_tools import"):
        await load(readonly=True)

    # The partially-registered tool is live AND tracked despite the raise.
    assert "partial_tool_select" in await live_names()
    assert loader_mod._registered_tools["select_tools"] == {"partial_tool_select"}

    # Tracked means removable: a later run can deregister the partial tool.
    loader_mod._deregister_module_tools("select_tools")
    assert "partial_tool_select" not in await live_names()


async def test_loader_raises_on_name_collision(load):
    colliding = schema(
        table("a_b.c", [col("id", "int")]),
        table("a.b_c", [col("id", "int")]),
    )
    with pytest.raises(ValueError, match="collision"):
        await load(readonly=True, tables=colliding)
