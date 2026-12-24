"""Base classes shared by the per-operation tool generators."""

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from tai42_mcp_dynamic_postgres.gen.folder import write_whole
from tai42_mcp_dynamic_postgres.gen.schema.introspect import ColumnInfo, ForeignKey, TableInfo

# The imports every generated module starts with; each generator adds its own below them.
TOOL_IMPORTS = """# This file is auto-generated. Do not edit manually.

import uuid
from typing import Any, Optional, List, Union
from pydantic import BaseModel, Field
from tai42_mcp_dynamic_postgres.core.app import mcp_app
from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValue
from tai42_mcp_dynamic_postgres.gen.schema.column_types import (
    Array, Date, Given, Numeric, Real, Time, Timestamp, Timestamptz, Timetz,
)
"""

# (model_code, tool_code) for one generated tool; model_code may be empty.
Chunk = Tuple[str, str]


def names(columns: Iterable[ColumnInfo]) -> List[str]:
    """Return the names of ``columns``."""
    return [col.name for col in columns]


def column_values_source(columns: Iterable[Tuple[str, ColumnInfo]]) -> str:
    """Return the source of the mapping that gives a runtime helper each of the named ``columns``."""
    values = ((name, f", {col.form!r}" if col.form else "", col.python_type) for name, col in columns)
    return "{" + ", ".join(f"{name!r}: ColumnValue({python_type}{form})" for name, form, python_type in values) + "}"


def may_hold_null(annotation: str) -> bool:
    """Whether a column read as ``annotation`` may hold a null."""
    return annotation.startswith("Optional[")


def strip_optional(annotation: str) -> str:
    """Return ``annotation`` without the ``Optional`` around it."""
    if annotation.startswith("Optional[") and annotation.endswith("]"):
        return annotation[len("Optional[") : -1]
    return annotation


def written_columns(columns: Iterable[ColumnInfo]) -> List[Tuple[str, str]]:
    """Return the name of each of ``columns`` and the type of a value written to it: a null only where it takes one."""
    return [(col.name, col.python_type if col.nullable else strip_optional(col.python_type)) for col in columns]


def can_choose_rows(table_info: TableInfo, allow_unfiltered: bool) -> bool:
    """Whether an update or a delete can say which rows it writes: by a column to filter by, or as all of them."""
    return bool(table_info.readable) or allow_unfiltered


class BaseGen(ABC):
    """Base for a generator that emits one tool module for a given operation prefix."""

    def __init__(self, prefix: str, imports: str, template: str, ignore_columns: Optional[List[str]] = None) -> None:
        """Store the operation ``prefix``, module imports, tool template, and ignored columns."""
        self.prefix = prefix
        self.imports = imports
        self.template = template
        self.ignore_columns = ignore_columns or []

    @abstractmethod
    def tool_chunks(self, tables: Dict[str, TableInfo], fks: List[ForeignKey]) -> Iterable[Chunk]:
        """Yield a ``(model_code, tool_code)`` pair per generated tool."""

    @property
    def module_name(self) -> str:
        """Importable module name of this generator's tool file."""
        return f"{self.prefix}_tools"

    @property
    def file_name(self) -> str:
        """Name of this generator's tool file."""
        return f"{self.module_name}.py"

    def func_name(self, table: str) -> str:
        """Tool function name for ``table``, flattening ``schema.table`` to ``schema_table``."""
        return f"{self.prefix}_{table.replace('.', '_')}"

    def generate_tools(self, tables: Dict[str, TableInfo], fks: List[ForeignKey]) -> List[str]:
        """Return the module imports followed by each tool's model and tool code."""
        chunks = [self.imports]
        for model_code, tool_code in self.tool_chunks(tables, fks):
            chunks.append(model_code)
            chunks.append(tool_code)
        return chunks

    def generate_file(self, folder: Path, tables: Dict[str, TableInfo], fks: List[ForeignKey]) -> None:
        """Write the generated tool module into ``folder``."""
        write_whole(folder / self.file_name, "".join(self.generate_tools(tables, fks)))


class TableGen(BaseGen):
    """Base for generators that emit one tool per table."""

    def tool_chunks(self, tables: Dict[str, TableInfo], fks: List[ForeignKey]) -> Iterable[Chunk]:
        """Yield one chunk per table the role may run this operation on."""
        for table_info in tables.values():
            chunk = self.generate_tool(table_info)
            if chunk is not None:
                yield chunk

    @abstractmethod
    def generate_tool(self, table_info: TableInfo) -> Optional[Chunk]:
        """Build the (model_code, tool_code) for a single table, or None to skip it."""

    def included(self, columns: List[ColumnInfo]) -> List[ColumnInfo]:
        """Return the columns kept after applying ``ignore_columns``."""
        return [col for col in columns if col.name not in self.ignore_columns]
