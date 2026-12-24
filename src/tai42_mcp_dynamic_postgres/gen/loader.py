"""Generate the tool files of a start and register their tools on the app."""

import logging
import sys
from importlib.abc import FileLoader, SourceLoader
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Dict, List, Optional, Set

from tai42_mcp_dynamic_postgres import tools
from tai42_mcp_dynamic_postgres.config.settings import postgres_settings
from tai42_mcp_dynamic_postgres.core import app as app_module
from tai42_mcp_dynamic_postgres.gen.builders.base_gen import BaseGen
from tai42_mcp_dynamic_postgres.gen.builders.delete_gen import DeleteGen
from tai42_mcp_dynamic_postgres.gen.builders.insert_gen import InsertGen
from tai42_mcp_dynamic_postgres.gen.builders.select_gen import SelectGen
from tai42_mcp_dynamic_postgres.gen.builders.select_joined_gen import SelectJoinedGen
from tai42_mcp_dynamic_postgres.gen.builders.update_gen import UpdateGen
from tai42_mcp_dynamic_postgres.gen.folder import tools_folder
from tai42_mcp_dynamic_postgres.gen.schema.introspect import TableInfo, introspect_schema

_logger = logging.getLogger(__name__)

# Tool names this loader registered on the shared app, keyed by generated-module
# name. Tracked so a repeat ``load_dynamic_tools`` call can refresh or deregister a
# module's tools instead of leaking stale ones.
_registered_tools: Dict[str, Set[str]] = {}


async def _live_tool_names() -> Set[str]:
    """Names of every tool currently registered on the shared app."""
    return {tool.name for tool in await app_module.mcp_app.local_provider.list_tools()}


def _deregister_module_tools(module_name: str) -> None:
    """Remove and forget the tools previously registered by ``module_name``."""
    provider = app_module.mcp_app.local_provider
    for tool_name in _registered_tools.pop(module_name, set()):
        provider.remove_tool(tool_name)


def _check_name_collisions(tables: Dict[str, TableInfo]) -> None:
    """Fail loudly if two ``schema.table`` names flatten to the same tool name.

    Tool and model names replace ``.`` with ``_``, so ``a_b.c`` and ``a.b_c``
    both become ``a_b_c`` and one tool would silently shadow the other.
    """
    seen: Dict[str, str] = {}
    for qualified in tables:
        flat = qualified.replace(".", "_")
        if flat in seen:
            raise ValueError(
                f"Table name collision: {seen[flat]!r} and {qualified!r} both flatten to {flat!r}, "
                f"which would generate colliding tool and model names. Rename one of them, or expose "
                f"them under non-colliding schema/table names."
            )
        seen[flat] = qualified


def _check_select_joined_name_collisions(gen: SelectJoinedGen, tables: Dict[str, TableInfo]) -> None:
    """Fail loudly if two ``--select-joined`` groups derive the same tool/model name.

    Flattened join names like ``a,b_c`` and ``a_b,c`` can collapse together, and
    FastMCP overwrites a duplicate tool name (warn, no raise), silently shadowing
    one join tool.
    """
    seen: Dict[str, List[str]] = {}
    for group in gen.join_groups:
        name = gen.func_name(gen.joined_group_name(group, tables))
        if name in seen:
            raise ValueError(
                f"Select-joined name collision: groups {seen[name]} and {group} both derive the tool "
                f"and model name {name!r}, so one join tool would silently overwrite the other. The name holds "
                f"the schema of a group's first table and the names of all its tables, without their schemas: "
                f"start one of the groups with another table, or rename a table."
            )
        seen[name] = group


def _warn_of_unknown_columns(gen_list: List[BaseGen], tables: Dict[str, TableInfo]) -> None:
    """Name in one warning the columns to leave out that no table has.

    ``id`` is not named: updates leave it out by default, whether a table has it or not.
    """
    known = {"id"} | {col.name for info in tables.values() for col in info.columns}
    unknown = [
        f"--ignore-{gen.prefix.replace('_', '-')}-column {name}"
        for gen in gen_list
        for name in gen.ignore_columns
        if name not in known
    ]
    if unknown:
        _logger.warning(
            "No table that gets a tool has a column of this name that the connected role (PG_USER) may use, so nothing "
            "is left out: %s",
            ", ".join(unknown),
        )


def _build_generators(
    readonly: bool,
    allow_unfiltered: bool,
    ignore_insert_columns: Optional[List[str]],
    ignore_select_columns: Optional[List[str]],
    ignore_update_columns: Optional[List[str]],
    ignore_select_joined_columns: Optional[List[str]],
    select_joined: Optional[List[List[str]]],
) -> List[BaseGen]:
    """Assemble the generator set for this load.

    Write generators are dropped in ``readonly`` mode so no insert/update/delete
    tool is ever emitted.
    """
    gen_list: List[BaseGen] = []
    gen_list.append(SelectJoinedGen(select_joined, ignore_select_joined_columns))
    gen_list.append(SelectGen(ignore_select_columns))

    if not readonly:
        gen_list.append(InsertGen(ignore_insert_columns))
        gen_list.append(UpdateGen(ignore_update_columns, allow_unfiltered=allow_unfiltered))
        gen_list.append(DeleteGen(allow_unfiltered=allow_unfiltered))

    return gen_list


async def _generate_tool_files(gen_list: List[BaseGen], folder: Path, overwrite: bool) -> None:
    """Introspect the schema and write each generator's tool file into ``folder``.

    Without ``overwrite`` a file that is there is kept. Schema/table and
    select-joined name collisions are checked before any write.
    """
    to_generate = [gen for gen in gen_list if overwrite or not (folder / gen.file_name).exists()]
    if to_generate:
        tables, fks = await introspect_schema()
        _check_name_collisions(tables)
        for gen in to_generate:
            if isinstance(gen, SelectJoinedGen):
                _check_select_joined_name_collisions(gen, tables)
        _warn_of_unknown_columns(to_generate, tables)
        for gen in to_generate:
            gen.generate_file(folder, tables, fks)


class _GeneratedToolLoader(FileLoader, SourceLoader):
    """Loads a generated file from its text alone.

    Python's own source loader takes the bytecode of an earlier file of the same
    length written in the same second for the bytecode of this one.
    """


def _import_file(module_name: str, path: Path) -> None:
    """Run the file at ``path`` as a new module ``module_name``."""
    spec = spec_from_file_location(module_name, path, loader=_GeneratedToolLoader(module_name, str(path)))
    if spec is None or spec.loader is None:
        raise ImportError(f"no module can be made of {path}")
    module = module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[module_name]
        raise


async def _import_and_track_tools(gen_list: List[BaseGen], folder: Path) -> None:
    """Import exactly this load's tool modules from ``folder`` and track the tools each registers.

    Tools of modules no longer generated are deregistered. Tracking runs in
    ``finally`` so tools registered before a mid-module raise are still
    removable, not leaked.
    """
    expected_modules = {gen.module_name for gen in gen_list}
    for stale_module in [name for name in _registered_tools if name not in expected_modules]:
        _deregister_module_tools(stale_module)

    for gen in gen_list:
        module_name = f"{tools.__name__}.{gen.module_name}"
        # Drop this module's previously-registered tools first so an import
        # registers them cleanly instead of warning on a duplicate name.
        _deregister_module_tools(gen.module_name)
        before = await _live_tool_names()
        try:
            _import_file(module_name, folder / gen.file_name)
        except ImportError as e:
            raise ImportError(f"Failed to import generated tool module {module_name!r}: {e}") from e
        finally:
            _registered_tools[gen.module_name] = await _live_tool_names() - before


async def load_dynamic_tools(
    overwrite: bool = True,
    readonly: bool = False,
    allow_unfiltered: bool = False,
    ignore_insert_columns: Optional[List[str]] = None,
    ignore_select_columns: Optional[List[str]] = None,
    ignore_update_columns: Optional[List[str]] = None,
    ignore_select_joined_columns: Optional[List[str]] = None,
    select_joined: Optional[List[List[str]]] = None,
) -> None:
    """Generate and (re)register the scoped tools for the live schema.

    Without ``overwrite``, files an earlier start wrote with the same choices are
    used as they are. With no ``ignore_insert_columns``, an ``id`` the database
    fills is left out of the insert tools. Safe to call again in the same
    process: every module is imported anew and tools of no-longer-generated
    modules are deregistered. A load that leaves no tool warns.
    """
    gen_list = _build_generators(
        readonly,
        allow_unfiltered,
        ignore_insert_columns,
        ignore_select_columns,
        ignore_update_columns,
        ignore_select_joined_columns,
        select_joined,
    )
    folder = tools_folder(
        readonly=readonly,
        allow_unfiltered=allow_unfiltered,
        ignore_insert_columns=ignore_insert_columns,
        ignore_select_columns=ignore_select_columns,
        ignore_update_columns=ignore_update_columns,
        ignore_select_joined_columns=ignore_select_joined_columns,
        select_joined=select_joined,
    )
    await _generate_tool_files(gen_list, folder, overwrite)
    await _import_and_track_tools(gen_list, folder)
    if not any(_registered_tools.values()):
        settings = postgres_settings()
        _logger.warning(
            "The server has no tool: with these options there is none for what the role %r (PG_USER) may use in the "
            "database %r (PG_DB). Check both names, and the rights the role was granted. A foreign table, and "
            "the tables and views an extension brings, get no tool.",
            settings.user,
            settings.db,
        )
