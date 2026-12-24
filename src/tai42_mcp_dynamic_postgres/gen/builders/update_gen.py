"""Generator for the per-table ``update`` tool and its partial-update model."""

from typing import List, Optional, Tuple

from tai42_mcp_dynamic_postgres.gen.builders.base_gen import TOOL_IMPORTS, Chunk, TableGen, column_values_source
from tai42_mcp_dynamic_postgres.gen.schema.codegen import sql_columns_to_pydantic_model
from tai42_mcp_dynamic_postgres.gen.schema.introspect import TableInfo

_FUNC_PREFIX = "update"

_IMPORTS = f"""{TOOL_IMPORTS}from tai42_mcp_dynamic_postgres.gen.templates.update import update_tmpl
from tai42_mcp_dynamic_postgres.gen.filters.models import WhereFilter

"""

_TOOL_TEMPLATE = '''
COLUMNS_{func_name} = {columns}
WRITTEN_{func_name} = {written}

@mcp_app.tool(tags={{"postgres"}})
async def {func_name}(data: {model_name}, where: Optional[WhereFilter] = None) -> int:
    """
    Updates rows in the `{table}` table.

    Parameters:
        data: Partial `{model_name}` object with fields to update. At least one
              field must be set; an empty payload raises.
        where: Filters selecting the rows to update, using `WhereFilter`.
               A WHERE filter is required unless the server was started with
               --allow-unfiltered; updating with no filter otherwise raises.

    Returns:
        Number of rows updated in the `{table}` table.
    """
    return await update_tmpl(
        "{table}",
        COLUMNS_{func_name},
        WRITTEN_{func_name},
        data,
        where,
        allow_unfiltered={allow_unfiltered},
    )
'''


class UpdateGen(TableGen):
    """Emits an ``update`` tool and partial-update model per writable table."""

    def __init__(self, ignore_columns: Optional[List[str]] = None, allow_unfiltered: bool = False) -> None:
        """Configure the generator, excluding ``ignore_columns`` and optionally allowing unfiltered updates."""
        super().__init__(_FUNC_PREFIX, _IMPORTS, _TOOL_TEMPLATE, ignore_columns)
        self.allow_unfiltered = allow_unfiltered

    def generate_tool(self, table_info: TableInfo) -> Optional[Chunk]:
        """Build the update model and tool code for ``table_info``, or None to skip it."""
        included = self.included(table_info.updatable)
        # No column left to update -> the tool can never set a field and
        # raises on every call. Skip rather than register a dead tool.
        if not included:
            return None

        # All update fields are optional (partial update).
        optional_columns: List[Tuple[str, str]] = []
        for col in included:
            typ = col.python_type if col.python_type.startswith("Optional[") else f"Optional[{col.python_type}]"
            optional_columns.append((col.name, typ))

        model_name, model_code = sql_columns_to_pydantic_model(
            self.prefix, table_info.qualified, optional_columns, refuse_unknown=True
        )

        tool_code = self.template.format(
            func_name=self.func_name(table_info.qualified),
            model_name=model_name,
            table=table_info.qualified,
            # WHERE may filter on any readable column, even ones excluded from updates.
            columns=column_values_source((col.name, col) for col in table_info.readable),
            written=column_values_source((col.name, col) for col in included),
            allow_unfiltered=repr(self.allow_unfiltered),
        )

        return model_code, tool_code
