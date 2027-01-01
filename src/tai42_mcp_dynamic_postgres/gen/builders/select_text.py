"""The generated text every ``select`` tool has, single-table or joined: its module's imports and its signature."""

from tai42_mcp_dynamic_postgres.gen.builders.base_gen import TOOL_IMPORTS

SELECT_SIGNATURE = """
COLUMNS_{func_name} = {columns}

@mcp_app.tool(tags={{"postgres"}})
async def {func_name}(where: Optional[WhereFilter] = None, order_by: Optional[List[OrderByItem]] = None, \
limit: Optional[int] = None, offset: Optional[int] = None) -> List[{model_name}]:
"""


def select_imports(prefix: str) -> str:
    """Return the imports of the module whose tools call the runtime helper of ``prefix``."""
    return f"""{TOOL_IMPORTS}from tai42_mcp_dynamic_postgres.gen.templates.{prefix} import {prefix}_tmpl
from tai42_mcp_dynamic_postgres.gen.filters.models import WhereFilter
from tai42_mcp_dynamic_postgres.gen.order.models import OrderByItem

"""
