"""Generator for the per-table ``delete`` tool."""

from typing import Optional

from tai42_mcp_dynamic_postgres.gen.builders.base_gen import (
    TOOL_IMPORTS,
    Chunk,
    TableGen,
    can_choose_rows,
    column_values_source,
)
from tai42_mcp_dynamic_postgres.gen.schema.introspect import TableInfo

_FUNC_PREFIX = "delete"

_IMPORTS = f"""{TOOL_IMPORTS}from tai42_mcp_dynamic_postgres.gen.templates.delete import delete_tmpl
from tai42_mcp_dynamic_postgres.gen.filters.models import WhereFilter

"""

_TOOL_TEMPLATE = '''
COLUMNS_{func_name} = {columns}

@mcp_app.tool(tags={{"postgres"}})
async def {func_name}(where: Optional[WhereFilter] = None) -> int:
    """
    Deletes rows from the `{table}` table.

    Parameters:
        where: Filters selecting the rows to delete, using `WhereFilter`.
               A WHERE filter is required unless the server was started with
               --allow-unfiltered; deleting with no filter otherwise raises.

    Returns:
        Number of rows deleted from the `{table}` table.
    """

    return await delete_tmpl("{table}", COLUMNS_{func_name}, where, allow_unfiltered={allow_unfiltered})
'''


class DeleteGen(TableGen):
    """Emits a ``delete`` tool per table the role may delete from.

    One it may read no column of, to filter by, has a tool only where unfiltered deletes are allowed.
    """

    def __init__(self, allow_unfiltered: bool = False) -> None:
        """Configure the generator, optionally allowing deletes with no WHERE filter."""
        super().__init__(_FUNC_PREFIX, _IMPORTS, _TOOL_TEMPLATE)
        self.allow_unfiltered = allow_unfiltered

    def generate_tool(self, table_info: TableInfo) -> Optional[Chunk]:
        """Build the delete tool code for ``table_info`` (no model), or None to skip it."""
        if not (table_info.deletable and can_choose_rows(table_info, self.allow_unfiltered)):
            return None
        tool_code = self.template.format(
            func_name=self.func_name(table_info.qualified),
            table=table_info.qualified,
            # DELETE has no body columns, but WHERE may filter on any readable column.
            columns=column_values_source((col.name, col) for col in table_info.readable),
            allow_unfiltered=repr(self.allow_unfiltered),
        )
        return "", tool_code  # No model needed for delete
