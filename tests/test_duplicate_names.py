"""No public name of the package, and no key of its settings, has two modules that define it.

A name is public when a module defines it without a leading underscore: a function, a class, a type alias or a constant,
at the top level or inside an ``if``, a ``try`` or another statement there. A setting key is an environment variable a
settings class reads. A re-export defines nothing: an import, or an assignment whose whole value is the same name read
straight off a module, ``Name = module.Name``. A module is what an ``import`` statement imports or a source file of the
package; any other imported name is an object, and the same name read off it defines its name.

The variable of a loop or of a ``with`` is not read: it names no definition. Tests and scripts are left out: their names
are for their own file, but for a few shared helpers.

An entry names one module that defines the name: the first repeat of a name is an entry for each of its two modules, a
further copy is one more, and a copy removed takes its own entry away, or both when one definition is left.
"""

import ast
import inspect
from collections import defaultdict
from importlib import import_module
from importlib.util import resolve_name
from pathlib import PurePosixPath

import pytest
from pydantic_settings import BaseSettings, EnvSettingsSource

from baseline import BASELINES, compare, differences, write_baseline
from package_source import PACKAGE, source_modules

DEFINITIONS = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


def top_level_statements(node):
    """Yield each statement under ``node`` that stands outside every function and class."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.stmt):
            yield child
        if not isinstance(child, DEFINITIONS):
            yield from top_level_statements(child)


def assigned_names(node):
    """Return the plain names ``node`` assigns, those of an unpacking too."""
    targets = []
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, ast.AnnAssign):
        targets = [node.target]
    elif isinstance(node, ast.TypeAlias):
        targets = [node.name]
    parts = [part for target in targets for part in ast.walk(target)]
    return [part.id for part in parts if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store)]


def dotted_name(path):
    """Return the dotted name of the module at ``path`` under the package; an ``__init__.py`` has its folder's."""
    parts = PurePosixPath(path).with_suffix("").parts
    return ".".join([PACKAGE.name, *(part for part in parts if part != "__init__")])


def imported_names(tree, package):
    """Return each name the imports of ``tree``, a module of ``package``, bind outside a function, with its origin."""
    names = {}
    for node in top_level_statements(tree):
        if isinstance(node, ast.ImportFrom):
            source = resolve_name("." * node.level + (node.module or ""), package)
            names |= {alias.asname or alias.name: f"{source}.{alias.name}" for alias in node.names}
        elif isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                names[alias.asname or top] = alias.name if alias.asname else top
    return names


def imported_modules(tree):
    """Return the dotted name of each module the ``import`` statements of ``tree`` import, its parent packages too."""
    return {
        ".".join(parts[:end])
        for node in top_level_statements(tree)
        if isinstance(node, ast.Import)
        for parts in (alias.name.split(".") for alias in node.names)
        for end in range(1, len(parts) + 1)
    }


def re_exported_name(node, imported, modules):
    """Return the name an assignment reads straight off a module, one of the dotted names ``modules``."""
    if not isinstance(node, ast.Assign | ast.AnnAssign) or not isinstance(node.value, ast.Attribute):
        return None
    first, *rest = ast.unparse(node.value.value).split(".")
    return node.value.attr if ".".join([imported.get(first, ""), *rest]) in modules else None


def public_names(tree, package, modules):
    """Yield each public name ``tree``, a module of ``package``, defines, with its line.

    ``modules`` holds the dotted names of the source files.
    """
    imported = imported_names(tree, package)
    modules = modules | imported_modules(tree)
    for node in top_level_statements(tree):
        definition = isinstance(node, DEFINITIONS)
        re_exported = re_exported_name(node, imported, modules)
        for name in [node.name] if definition else assigned_names(node):
            if name != re_exported and not name.startswith("_"):
                yield name, node.lineno


def settings_classes(module, base=BaseSettings):
    """Yield each settings class the imported ``module`` defines, at any depth."""
    for heir in base.__subclasses__():
        if heir.__module__ == module:
            yield heir
        yield from settings_classes(module, heir)


def setting_keys(settings):
    """Yield each environment variable the class ``settings`` reads, in the case the library looks it up in."""
    source = EnvSettingsSource(settings)
    for name, field in settings.model_fields.items():
        # No public method of the library names the variables of a field.
        for _, variable, _ in source._extract_field_info(field, name):
            yield variable


def name_owners(modules):
    """Return the lines that define each public name of ``modules`` (path to syntax tree), by module."""
    owners = defaultdict(lambda: defaultdict(list))
    files = {dotted_name(path) for path in modules}
    for path, tree in modules.items():
        package = dotted_name(PurePosixPath(path).with_name("__init__.py"))
        try:
            names = list(public_names(tree, package, files))
        except ImportError as error:
            raise ImportError(f"{path}: {error}") from error
        for name, line in names:
            owners[f"name {name}"][path].append(line)
    return owners


def setting_owners(paths):
    """Return the lines of the settings classes that read each setting key, by module of the package in ``paths``."""
    owners = defaultdict(lambda: defaultdict(list))
    for path in paths:
        module = import_module(dotted_name(path))
        for settings in settings_classes(module.__name__):
            for key in setting_keys(settings):
                owners[f"setting {key}"][path].append(inspect.getsourcelines(settings)[1])
    return owners


def duplicate_entries(owners):
    """Return an entry, with its place, for each module of each name in ``owners`` that two modules or more define."""
    return {
        f"{name}: {module}": f"{', '.join(f'line {line}' for line in lines)}; another module defines it too"
        for name, modules in owners.items()
        if len(modules) > 1
        for module, lines in modules.items()
    }


def names_of(source):
    """Return the public names of ``source``, a module of a package whose files are its own and that of ``one``."""
    return list(public_names(ast.parse(source), "package", {"package", "package.one"}))


@pytest.mark.parametrize("source", ["def x(): ...", "class x: ...", "x = 1", "x: int = 1", "type x = int"])
def test_a_definition_at_the_top_level_is_a_public_name(source):
    assert names_of(source) == [("x", 1)]


@pytest.mark.parametrize(
    ("source", "line"),
    [
        ("if posix:\n    x = 1", 2),
        ("if posix: ...\nelse:\n    def x(): ...", 3),
        ("try:\n    class x: ...\nexcept ImportError: ...", 2),
        ("try: ...\nexcept ImportError:\n    x = None", 3),
        ("with opened:\n    x = 1", 2),
        ("match posix:\n    case True:\n        x = 1", 3),
        ("x, _y = 1, 2", 1),
        ("[_y, *x] = 1, 2", 1),
    ],
)
def test_a_name_defined_inside_a_statement_or_by_an_unpacking_is_a_public_name(source, line):
    assert names_of(source) == [("x", line)]


def test_a_re_export_by_assignment_defines_nothing_where_its_import_stands_inside_a_statement():
    assert names_of("try:\n    from package import one\n    Thing = one.Thing\nexcept ImportError: ...") == []


def test_an_import_above_the_top_package_is_an_error_that_names_its_module():
    with pytest.raises(ImportError, match=r"gen/one\.py"):
        name_owners({"gen/one.py": ast.parse("from .... import x")})


@pytest.mark.parametrize("source", ["from one import x", "_x = 1", "def _y():\n    x = 1", "held.x, held[1] = 1, 2"])
def test_what_defines_nothing_public_is_no_public_name(source):
    assert names_of(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "from package import one\nThing = one.Thing",
        "from package import one as origin\nThing: TypeAlias = origin.Thing",
        "import package.one\nThing = package.one.Thing",
        "from package import one\nTHING = one.THING",
        "from . import one\nThing = one.Thing",
        "import package.one as origin\nThing = origin.Thing",
        "import os\ngetcwd = os.getcwd",
    ],
)
def test_a_re_export_by_assignment_defines_nothing(source):
    assert names_of(source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("from package import one\nThing = one.Other", id="another name"),
        pytest.param("from package import one\nThing = one.Thing | None", id="a union on it"),
        pytest.param("from package import one\nThing = one.Thing[int]", id="a subscript of it"),
        pytest.param("from package import one\nThing = one.Thing()", id="a call of it"),
        pytest.param("from package import one\nThing = [one.Thing]", id="a list of it"),
        pytest.param("from package import one\ntype Thing = one.Thing", id="a new alias object"),
        pytest.param("from package.one import Held\nThing = Held.Thing", id="read from a class"),
        pytest.param("from package import one\nThing = one.Held.Thing", id="read from a class of a module"),
        pytest.param("from package.one import held\nThing = held.Thing", id="read from an imported object"),
        pytest.param("from package import one\nThing = one.held.Thing", id="read from an object of a module"),
        pytest.param("held = 1\nThing = held.Thing", id="read from a name no import binds"),
    ],
)
def test_an_assignment_that_re_exports_nothing_defines_its_name(source):
    assert ("Thing", 2) in names_of(source)


def test_each_name_of_an_assignment_with_several_is_judged_on_its_own():
    source = "from package import one\nOther = Thing = one.Thing"
    assert names_of(source) == [("Other", 2)]


def entries_of(sources):
    """Return the entries of the modules ``sources`` (path to source text)."""
    return duplicate_entries(name_owners({path: ast.parse(source) for path, source in sources.items()}))


@pytest.mark.parametrize(
    ("before", "after", "said"),
    [
        pytest.param("abc", "abc", [], id="nothing changed"),
        pytest.param("abc", "ab", ["STALE name x: c.py"], id="one copy of three removed"),
        pytest.param("abc", "abcd", ["NEW name x: d.py  (line 1;"], id="a fourth copy"),
        pytest.param("ab", "a", ["STALE name x: a.py", "STALE name x: b.py"], id="the last repeat removed"),
        pytest.param("a", "ab", ["NEW name x: a.py  (line 1;", "NEW name x: b.py  (line 1;"], id="the first repeat"),
    ],
)
def test_the_entries_a_copy_added_or_removed_changes(tmp_path, before, after, said):
    baseline = tmp_path / "names.txt"
    baseline.write_text("# What stands.\n")
    write_baseline(entries_of({f"{module}.py": "x = 1" for module in before}), baseline)
    lines = compare(entries_of({f"{module}.py": "x = 1" for module in after}), baseline)
    assert len(lines) == len(said)
    assert all(line.startswith(start) for line, start in zip(lines, said, strict=True))


def test_a_name_is_a_module_when_the_package_has_its_file():
    reads = "from .one import held\nthing = held.thing"
    sources = {"gen/one/__init__.py": "held = 1", "gen/a.py": reads, "gen/b.py": reads}
    assert list(entries_of(sources)) == ["name thing: gen/a.py", "name thing: gen/b.py"]
    assert entries_of({**sources, "gen/one/held.py": "thing = 1"}) == {}


def test_a_module_is_one_entry_of_a_name_however_often_it_defines_it():
    twice = "x = 1\nx = 2"
    assert entries_of({"a.py": twice}) == {}
    assert entries_of({"a.py": twice, "b.py": "x = 1"}) == {
        "name x: a.py": "line 1, line 2; another module defines it too",
        "name x: b.py": "line 1; another module defines it too",
    }


def defined(source, module):
    """Return the settings classes ``source`` defines when it runs as ``module``."""
    exec(f"from pydantic import *\nfrom pydantic_settings import *\n{source}", {"__name__": module})
    return list(settings_classes(module))


@pytest.mark.parametrize(
    ("source", "keys"),
    [
        ("class Sample(BaseSettings, env_prefix='PG_'):\n    host: str", {"pg_host"}),
        ("class Sample(BaseSettings):\n    server: str = Field(alias='PG_HOST')", {"pg_host"}),
        (
            "from typing import Annotated\n"
            "class Sample(BaseSettings):\n    server: Annotated[str, Field(validation_alias='PG_HOST')]",
            {"pg_host"},
        ),
        (
            "class Sample(BaseSettings):\n    server: str = Field(validation_alias=AliasChoices('SERVER', 'PG_HOST'))",
            {"server", "pg_host"},
        ),
        (
            "class Sample(BaseSettings):\n"
            "    model_config = {'alias_generator': lambda name: f'PG_{name.upper()}'}\n    host: str",
            {"pg_host"},
        ),
        ("class Sample(BaseSettings, env_prefix='PG_', case_sensitive=True):\n    host: str", {"PG_host"}),
        ("class Sample(BaseSettings, env_prefix='MY_'):\n    labels: dict = {**{'PG_HOST': 1}}", {"my_labels"}),
    ],
)
def test_a_setting_key_is_the_one_the_library_reads(request, source, keys):
    (sample,) = defined(source, request.node.name)
    assert set(setting_keys(sample)) == keys


@pytest.mark.parametrize(
    ("source", "names"),
    [
        ("class Base(BaseSettings): ...\nclass Heir(Base): ...", ["Base", "Heir"]),
        ("from pydantic_settings import BaseSettings as Settings\nclass Sample(Settings): ...", ["Sample"]),
        ("class Outer:\n    class Inner(BaseSettings): ...", ["Inner"]),
        ("from tai42_mcp_dynamic_postgres.config.settings import PostgresSettings", []),
    ],
)
def test_a_settings_class_counts_only_where_it_is_defined(request, source, names):
    assert [settings.__name__ for settings in defined(source, request.node.name)] == names


def test_no_public_name_or_setting_key_has_two_owners(request):
    modules = dict(source_modules())
    owners = name_owners(modules) | setting_owners(modules)
    assert {name.split()[0] for name in owners} == {"name", "setting"}
    baseline = BASELINES / "duplicate_names.txt"
    problems = differences(duplicate_entries(owners), baseline, update=request.config.getoption("update_baseline"))
    assert not problems, "\n".join(problems)
