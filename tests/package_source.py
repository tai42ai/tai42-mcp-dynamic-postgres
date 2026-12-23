"""The source of the package, as the checks over all of it read it."""

import ast
from pathlib import Path

import tai42_mcp_dynamic_postgres

PACKAGE = Path(tai42_mcp_dynamic_postgres.__file__).parent


def source_modules():
    """Yield the path under the package and the syntax tree of each of its modules."""
    for path in sorted(PACKAGE.rglob("*.py")):
        yield path.relative_to(PACKAGE).as_posix(), ast.parse(path.read_text(), str(path))
