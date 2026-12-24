"""Generator for the per-table ``insert`` tool and its row model."""

from typing import List, Optional, Tuple

from tai42_mcp_dynamic_postgres.gen.builders.base_gen import TOOL_IMPORTS, Chunk, TableGen, column_values_source, names
from tai42_mcp_dynamic_postgres.gen.schema.codegen import field_name, sql_columns_to_pydantic_model
from tai42_mcp_dynamic_postgres.gen.schema.introspect import ColumnInfo, TableInfo

_FUNC_PREFIX = "insert"
# The model of the key an insert gives back is named for the row inserted.
_KEY_PREFIX = "inserted"

_IMPORTS = f"""{TOOL_IMPORTS}from tai42_mcp_dynamic_postgres.gen.column_values import given_values
from tai42_mcp_dynamic_postgres.gen.templates.insert import insert_tmpl

"""

_TOOL_TEMPLATE = '''
COLUMNS_{func_name} = {columns}

@mcp_app.tool(tags={{"postgres"}})
async def {func_name}(params: List[{model_name}], raise_on_conflict: bool = True) -> {return_type}:
    """
    Inserts multiple rows into the `{table}` table.

    Parameters:
        params: List of `{model_name}` objects in the order: {doc_params}
        raise_on_conflict: If True, raise an error on unique constraint conflict.
                           If False, conflicting rows will be ignored (ON CONFLICT DO NOTHING).

    Returns:
        {return_doc}
    """

    rows = params or []
    values = [({args},) for row in rows]
    # The columns each caller actually supplied, so an omitted column
    # takes its database DEFAULT while an explicit null is written as SQL NULL.
    provided_fields = [given_values(row).keys() for row in rows]

    return await insert_tmpl(
        "{table}",
        COLUMNS_{func_name},
        values,
        raise_on_conflict,
        default_columns={default_columns},
        key={key_model},
        provided_fields=provided_fields,
    )
'''


def _strip_optional(annotation: str) -> str:
    if annotation.startswith("Optional[") and annotation.endswith("]"):
        return annotation[len("Optional[") : -1]
    return annotation


def _is_filled_id(col: ColumnInfo) -> bool:
    return col.name == "id" and col.has_default


class InsertGen(TableGen):
    """Emits an ``insert`` tool and row model per writable table."""

    def __init__(self, ignore_columns: Optional[List[str]] = None) -> None:
        """Configure the generator, excluding ``ignore_columns`` from the insert model.

        With none given, an ``id`` column that the database fills is excluded.
        """
        super().__init__(_FUNC_PREFIX, _IMPORTS, _TOOL_TEMPLATE, ignore_columns)

    def _key_model(self, table_info: TableInfo) -> Tuple[str, str, str, str]:
        """Return the name and source of the primary key's row model, the tool's return type and its description.

        A table with no key has no model: the tool returns the row count.
        """
        pk = table_info.primary_key
        if not pk:
            doc = f"Number of rows inserted into the `{table_info.qualified}` table (no primary key to return)."
            return "None", "", "int", doc
        types = {col.name: _strip_optional(col.python_type) for col in table_info.columns}
        missing = [col for col in pk if col not in types]
        if missing:
            # A PK column is always among the introspected columns; a missing
            # one signals inconsistent introspection, so fail loud, not ``Any``.
            raise ValueError(
                f"Primary-key column {missing[0]!r} of table {table_info.qualified!r} is not among its "
                f"introspected columns {sorted(types)}; cannot determine the insert return type."
            )
        model_name, model_code = sql_columns_to_pydantic_model(
            _KEY_PREFIX, table_info.qualified, [(col, types[col]) for col in pk]
        )
        doc = (
            f"List of `{model_name}` objects, the primary key ({', '.join(pk)}) of each row inserted "
            f"into the `{table_info.qualified}` table."
        )
        return model_name, model_code, f"List[{model_name}]", doc

    def generate_tool(self, table_info: TableInfo) -> Optional[Chunk]:
        """Build the insert model and tool code for ``table_info``, or None to skip it."""
        insert_columns = [
            col for col in self.included(table_info.insertable) if self.ignore_columns or not _is_filled_id(col)
        ]
        # A table with no column left has nothing to insert via the tool; skip
        # it rather than emitting an empty, invalid values tuple.
        if not insert_columns:
            return None

        default_columns = [col.name for col in insert_columns if col.has_default]

        # Columns with a default (incl. serial/identity) and nullable columns are
        # omittable, so the database default / NULL applies when not supplied.
        model_columns: List[Tuple[str, str]] = []
        for col in insert_columns:
            typ = col.python_type
            if (col.has_default or col.nullable) and not typ.startswith("Optional["):
                typ = f"Optional[{typ}]"
            model_columns.append((col.name, typ))

        model_name, model_code = sql_columns_to_pydantic_model(
            self.prefix, table_info.qualified, model_columns, refuse_unknown=True
        )
        key_model, key_model_code, return_type, return_doc = self._key_model(table_info)

        tool_code = self.template.format(
            func_name=self.func_name(table_info.qualified),
            model_name=model_name,
            table=table_info.qualified,
            doc_params=", ".join(names(insert_columns)),
            # Trailing comma in the template keeps a single-column row a tuple.
            args=", ".join(f"row.{field_name(col)}" for col in names(insert_columns)),
            columns=column_values_source((col.name, col) for col in insert_columns),
            default_columns=repr(default_columns),
            key_model=key_model,
            return_type=return_type,
            return_doc=return_doc,
        )

        return model_code + key_model_code, tool_code
