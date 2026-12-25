"""Generator for the per-table ``select`` tool and its row model."""

from typing import List, Optional

from tai42_mcp_dynamic_postgres.gen.builders.base_gen import Chunk, TableGen, column_values_source, names
from tai42_mcp_dynamic_postgres.gen.builders.select_text import SELECT_SIGNATURE, select_imports
from tai42_mcp_dynamic_postgres.gen.schema.codegen import sql_columns_to_pydantic_model
from tai42_mcp_dynamic_postgres.gen.schema.introspect import TableInfo

_FUNC_PREFIX = "select"

_TOOL_TEMPLATE = (
    SELECT_SIGNATURE
    + '''    """
    Selects rows from the `{table}` table.

    Parameters:
        where: Optional filters to apply using `WhereFilter`. For vector similarity (KNN), include in field filters like {{"vector_field": {{"knn": {{"query": [floats], "distance": "l2", "threshold": 0.5}}}}}}; this adds a distance-threshold predicate. To order results by distance, pass a KNN item in `order_by`. Combine with AND/OR as needed.
        order_by: Optional list of fields and directions to order by, applied in the given order (use a KNN item to order by vector distance).
        limit: Optional maximum number of rows to return.
        offset: Optional number of leading rows to skip (pagination).

    Returns:
        List of `{model_name}` objects from the `{table}` table.
    """

    return await select_tmpl("{table}", COLUMNS_{func_name}, where, order_by, limit, offset, {model_name}, select_columns={select_columns})
'''
)


class SelectGen(TableGen):
    """Emits a ``select`` tool and row model per relation."""

    def __init__(self, ignore_columns: Optional[List[str]] = None) -> None:
        """Configure the generator, excluding ``ignore_columns`` from the projection."""
        super().__init__(_FUNC_PREFIX, select_imports(_FUNC_PREFIX), _TOOL_TEMPLATE, ignore_columns)

    def generate_tool(self, table_info: TableInfo) -> Optional[Chunk]:
        """Build the select model and tool code for ``table_info``, or None to skip it."""
        included = self.included(table_info.readable)
        # No column left to read -> empty projection and empty Row model, so the tool
        # would raise on every call. Skip rather than register a dead tool.
        if not included:
            return None

        model_columns = [(col.name, col.python_type) for col in included]
        model_name, model_code = sql_columns_to_pydantic_model(self.prefix, table_info.qualified, model_columns)

        tool_code = self.template.format(
            func_name=self.func_name(table_info.qualified),
            model_name=model_name,
            table=table_info.qualified,
            # WHERE/ORDER BY may reference any readable column, even ones excluded
            # from the returned model, so the allowlist uses the full set.
            columns=column_values_source((col.name, col) for col in table_info.readable),
            # The SQL projection lists only exposed columns, so ignored columns
            # are never fetched from the database (not just dropped from the model).
            select_columns=repr(names(included)),
        )

        return model_code, tool_code
