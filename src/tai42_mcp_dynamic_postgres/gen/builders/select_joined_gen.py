"""Generator for ``select_joined`` tools over FK-related table groups."""

import logging
from typing import Dict, Iterable, List, Optional, Set, Tuple

from tai42_mcp_dynamic_postgres.gen.builders.base_gen import BaseGen, Chunk, column_values_source
from tai42_mcp_dynamic_postgres.gen.builders.select_text import SELECT_SIGNATURE, select_imports
from tai42_mcp_dynamic_postgres.gen.joins import JoinCondition, JoinKey, JoinStep, SelectItem, own_and_earlier
from tai42_mcp_dynamic_postgres.gen.schema.codegen import may_hold_null, optional, sql_columns_to_pydantic_model
from tai42_mcp_dynamic_postgres.gen.schema.introspect import ColumnInfo, ForeignKey, TableInfo

_logger = logging.getLogger(__name__)

_FUNC_PREFIX = "select_joined"

_TOOL_TEMPLATE = (
    SELECT_SIGNATURE
    + '''    """
    Selects rows from joined tables: {tables_str}.
    Joined on: {conditions_str}.

    Parameters:
        where: Optional filters to apply using `WhereFilter` on aliased columns (schema_table_column). For vector similarity (KNN), include in field filters like {{"aliased_vector": {{"knn": {{"query": [floats], "distance": "l2", "threshold": 0.5}}}}}}; this adds a distance-threshold predicate. To order results by distance, pass a KNN item in `order_by`. Combine with AND/OR as needed.
        order_by: Optional list of fields and directions to order by (using aliased columns), applied in the given order.
        limit: Optional maximum number of rows to return.
        offset: Optional number of leading rows to skip (pagination).

    Returns:
        List of `{model_name}` objects from the joined tables.
    """

    return await select_joined_tmpl(
        {select_items},
        COLUMNS_{func_name},
        {from_parts},
        {joins},
        where,
        order_by,
        limit,
        offset,
        {model_name},
    )
'''
)


def _described(predicates: List[JoinCondition]) -> str:
    """Return a join predicate as text."""
    return " and ".join(f"{'.'.join(left)} = {'.'.join(right)}" for left, right in predicates)


class SelectJoinedGen(BaseGen):
    """Emits one ``select_joined`` tool and model per configured table group."""

    def __init__(
        self,
        join_groups: Optional[List[List[str]]] = None,
        ignore_columns: Optional[List[str]] = None,
    ) -> None:
        """Configure the generator with the join groups and columns to exclude."""
        super().__init__(_FUNC_PREFIX, select_imports(_FUNC_PREFIX), _TOOL_TEMPLATE, ignore_columns)
        self.join_groups = join_groups or []

    def tool_chunks(self, tables: Dict[str, TableInfo], fks: List[ForeignKey]) -> Iterable[Chunk]:
        """Yield one chunk per join group that projects at least one column."""
        for group in self.join_groups:
            chunk = self.generate_join_tool(group, tables, fks)
            if chunk is not None:
                yield chunk

    def joined_group_name(self, group: List[str], tables: Dict[str, TableInfo]) -> str:
        """Flattened ``schema_table1_table2_...`` base this group's tool and model derive from.

        Both the tool's ``func_name`` and its Pydantic model name build from this
        one string, so two groups producing the same value emit colliding names.
        """
        for t in group:
            if t not in tables or not tables[t].readable:
                raise ValueError(
                    f"--select-joined names {t!r}, which has no select tool. A table is named with its schema, "  # noqa: S608 - a message, not a query
                    "as in public.events, and has one only where the connected role (PG_USER) may SELECT from it; a "
                    "foreign table and a table an extension brings have none."
                )
        schema_name = tables[group[0]].schema
        table_names = "_".join(tables[g].name for g in group)
        return f"{schema_name}_{table_names}"

    def join_conditions(self, table_a: str, table_b: str, fks: List[ForeignKey]) -> List[List[JoinCondition]]:
        """Return the join predicate of each foreign key between two tables, in either direction."""
        return [
            [([*table.split("."), col], [*ref_table.split("."), ref]) for col, ref in zip(cols, ref_cols, strict=True)]
            for table, cols, ref_table, ref_cols in fks
            if (table, ref_table) in ((table_a, table_b), (table_b, table_a))
        ]

    def _build_join_steps(
        self, group: List[str], tables: Dict[str, TableInfo], fks: List[ForeignKey]
    ) -> List[JoinStep]:
        """Order the joins, binding each table to every previously-joined one a foreign key relates it to.

        Names the columns of a key the earlier table may hold null in a row, and what each of its columns there is
        declared as. Of several keys between two tables the first by constraint name is used; the others are named in a
        warning.
        """
        first = group[0]
        never_null = [[*first.split("."), c.name] for c in tables[first].readable if not may_hold_null(c.python_type)]
        declared = {f"{t}.{c.name}": c.declared_as for t in group for c in tables[t].readable}
        joins: List[JoinStep] = []
        for position, t in enumerate(group[1:], start=1):
            joined = group[:position]
            related = [found for prev in joined if (found := self.join_conditions(prev, t, fks))]
            if not related:
                raise ValueError(
                    f"No foreign key relationship found to join {t} with any of {joined}: there is none, or the "
                    "connected role (PG_USER) may not SELECT every column of it in both tables."
                )
            for used, *others in related:
                if others:
                    _logger.warning(
                        "The joined select over %s joins %s on %s; it does not use the other foreign key between "
                        "them: %s",
                        ", ".join(group),
                        t,
                        _described(used),
                        "; ".join(_described(other) for other in others),
                    )
            table_parts = t.split(".")
            keys: List[JoinKey] = []
            for predicates, *_ in related:
                earlier = [column for _, column in own_and_earlier(table_parts, predicates)]
                nullable = [column for column in earlier if column not in never_null]
                keys.append((predicates, nullable, [declared[".".join(column)] for column in earlier]))
            joins.append((table_parts, keys))
        return joins

    def _collect_join_columns(
        self, group: List[str], tables: Dict[str, TableInfo]
    ) -> Tuple[List[SelectItem], List[Tuple[str, ColumnInfo]]]:
        """Collect join columns under schema-qualified aliases.

        Aliasing keeps equal table names in different schemas (s1.users,
        s2.users) from colliding. Returns ``(select_items, columns)``,
        the columns by their alias; non-base-table columns are made Optional
        because an outer join can leave them null.
        """
        aliases: Set[str] = set()
        select_items: List[SelectItem] = []
        columns: List[Tuple[str, ColumnInfo]] = []
        base_table = group[0]
        for t in group:
            table_info = tables[t]
            parts = t.split(".")
            for col in table_info.readable:
                if col.name in self.ignore_columns:
                    continue
                alias = f"{table_info.schema}_{table_info.name}_{col.name}"
                if alias in aliases:
                    raise ValueError(f"Join alias collision on {alias!r}; column selections are ambiguous.")
                aliases.add(alias)
                select_items.append(([*parts, col.name], alias))
                typ = col.python_type
                if t != base_table and not may_hold_null(typ):
                    typ = optional(typ)
                columns.append((alias, col._replace(python_type=typ)))
        return select_items, columns

    def generate_join_tool(
        self, group: List[str], tables: Dict[str, TableInfo], fks: List[ForeignKey]
    ) -> Optional[Chunk]:
        """Build the joined model and tool code for ``group``, or None if it projects no columns."""
        if len(group) < 2:
            raise ValueError("Join group must have at least two tables.")

        joined_group = self.joined_group_name(group, tables)
        joins = self._build_join_steps(group, tables, fks)
        select_items, columns = self._collect_join_columns(group, tables)

        # All projected columns ignored -> empty SELECT and empty Row model, so the
        # tool would raise on every call. Skip rather than register a dead tool.
        if not select_items:
            return None

        from_parts = group[0].split(".")
        model_name, model_code = sql_columns_to_pydantic_model(
            self.prefix, joined_group, [(alias, col.python_type) for alias, col in columns]
        )

        tool_code = self.template.format(
            func_name=self.func_name(joined_group),
            model_name=model_name,
            tables_str=", ".join(group),
            conditions_str=", ".join(_described(predicates) for _, keys in joins for predicates, *_ in keys),
            select_items=repr(select_items),
            columns=column_values_source(columns),
            from_parts=repr(from_parts),
            joins=repr(joins),
        )

        return model_code, tool_code
