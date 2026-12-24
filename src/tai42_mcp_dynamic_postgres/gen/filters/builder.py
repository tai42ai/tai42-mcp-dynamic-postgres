"""Build parameterized SQL WHERE clauses from :class:`WhereFilter` payloads."""

from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

from psycopg import sql
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from tai42_mcp_dynamic_postgres.gen.column_values import ColumnValue, ColumnValues, ValueForm
from tai42_mcp_dynamic_postgres.gen.filters.models import FilterOp, LogicalFilter, WhereFilter
from tai42_mcp_dynamic_postgres.gen.joins import SelectItem
from tai42_mcp_dynamic_postgres.gen.vector import KNN_OPS, vector_literal

# Comparison operators that map directly to `<column> <op> %s`. Values are
# pre-built from string literals so they are never assembled from runtime text.
_COMPARISON_OPS: Dict[str, sql.SQL] = {
    "eq": sql.SQL("="),
    "ne": sql.SQL("!="),
    "gt": sql.SQL(">"),
    "gte": sql.SQL(">="),
    "lt": sql.SQL("<"),
    "lte": sql.SQL("<="),
    "like": sql.SQL("LIKE"),
    "not_like": sql.SQL("NOT LIKE"),
    "ilike": sql.SQL("ILIKE"),
    "not_ilike": sql.SQL("NOT ILIKE"),
}

# The operators that match a text against a pattern.
_PATTERN_OPS = frozenset({"like", "not_like", "ilike", "not_ilike"})

_EMPTY_FILTER = (
    "The provided `where` filter is empty, or holds an empty AND, OR or NOT: that part resolves to no predicate. "
    "Give each part a real condition, or leave it out. Omit `where` entirely to match all rows."
)

_NULL_NOT_COMPARED = (
    'A null value is not compared; to match empty or filled fields use {"is_null": true} or {"is_null": false}.'
)


# ``json`` has neither a comparison nor an order. A JSON null is a null here too: a caller reads both as null.
_COMPARED_AS: Dict[ValueForm, sql.SQL] = {
    "json": sql.SQL("NULLIF({}::jsonb, 'null')"),
    "jsonb": sql.SQL("NULLIF({}, 'null')"),
    "json_array": sql.SQL("{}::jsonb[]"),
}

# The kind of a value, by the function of its own type: a cast to ``jsonb`` fails on a ``json`` value that it cannot
# hold, and one to ``json`` writes a ``jsonb`` value out whole.
_NULL_TESTED_BY: Dict[ValueForm, sql.SQL] = {
    "json": sql.SQL("NULLIF(json_typeof({}), 'null')"),
    "jsonb": sql.SQL("NULLIF(jsonb_typeof({}), 'null')"),
}


class Column(NamedTuple):
    """A column a statement may name."""

    identifier: sql.Identifier
    value: ColumnValue

    @property
    def comparable(self) -> sql.Composable:
        """The column as a comparison or an order names it."""
        form = self.value.form
        return _COMPARED_AS[form].format(self.identifier) if form in _COMPARED_AS else self.identifier

    @property
    def null_tested(self) -> sql.Composable:
        """The column as ``IS NULL`` names it: a JSON null is one too, as a caller reads both as null."""
        form = self.value.form
        return _NULL_TESTED_BY[form].format(self.identifier) if form in _NULL_TESTED_BY else self.identifier

    def operand(self, value: Any) -> Any:
        """Return ``value`` as it is bound beside :attr:`comparable`."""
        return self.value.bind(value, Jsonb)


# A resolver maps an agent-facing field name to the column it is allowed
# to reference. A field absent from the resolver is rejected, so column names
# never reach the query as raw, unescaped text.
ColumnResolver = Dict[str, Column]


def resolver_from_columns(columns: ColumnValues) -> ColumnResolver:
    """Build a resolver for a single table from its columns by their unqualified names."""
    return {name: Column(sql.Identifier(name), value) for name, value in columns.items()}


def resolver_from_select_items(select_items: Iterable[SelectItem], columns: ColumnValues) -> ColumnResolver:
    """Build a resolver for a join from its select items. ``columns`` names each by its alias."""
    return {alias: Column(sql.Identifier(*parts), columns[alias]) for parts, alias in select_items}


def _resolve(field: str, resolver: ColumnResolver) -> Column:
    if field not in resolver:
        raise ValueError(f"Unknown filter field {field!r}. Allowed fields: {sorted(resolver)}")
    return resolver[field]


def _refusal(field: str, error: ValidationError) -> str:
    """Return what is wrong with the value of the filter on ``field``, in the words of the column's type."""
    details = error.errors()
    reasons = "; ".join(dict.fromkeys(detail["msg"] for detail in details))
    return f"The filter on {field!r} has the value {details[0]['input']!r}, which the column does not take: {reasons}"


def _pattern_operand(field: str, operator: str, column: Column, value: str) -> Any:
    """Return the pattern ``value`` as it is bound; a column whose type takes no such text raises."""
    try:
        return column.operand(value)
    except ValidationError as error:
        raise ValueError(
            f"The filter on {field!r} uses {operator!r}, which matches text alone, and the column is of another type."
        ) from error


def _operands(field: str, column: Column, items: List[Any]) -> List[Any]:
    """Return ``items`` as they are bound. A null among them would leave the list matching no row, or too few."""
    if any(item is None for item in items):
        raise ValueError(f"The filter on {field!r} holds a null in its list. {_NULL_NOT_COMPARED}")
    return [column.operand(item) for item in items]


def _render_condition(field: str, column: Column, condition: FilterOp, params: List[Any]) -> List[sql.Composable]:
    clauses: List[sql.Composable] = []
    ident = column.comparable
    for operator, value in condition.model_dump(exclude_none=True, by_alias=True).items():
        if operator == "knn":
            knn = condition.knn
            if knn is None:
                raise ValueError("knn filter present without operands")
            clauses.append(sql.SQL("{} {} (%s)::vector < %s").format(ident, KNN_OPS[knn.distance]))
            params.extend([vector_literal(knn.query), knn.threshold])
        elif operator in _COMPARISON_OPS:
            clauses.append(sql.SQL("{} {} %s").format(ident, _COMPARISON_OPS[operator]))
            is_pattern = operator in _PATTERN_OPS
            params.append(_pattern_operand(field, operator, column, value) if is_pattern else column.operand(value))
        elif operator == "is_null":
            null_sql = sql.SQL("NULL") if value else sql.SQL("NOT NULL")
            clauses.append(sql.SQL("{} IS {}").format(column.null_tested, null_sql))
        elif operator == "in":
            placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in value)
            clauses.append(sql.SQL("{} IN ({})").format(ident, placeholders))
            params.extend(_operands(field, column, value))
        elif operator == "not_in":
            placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in value)
            clauses.append(sql.SQL("{} NOT IN ({})").format(ident, placeholders))
            params.extend(_operands(field, column, value))
        elif operator == "between":
            clauses.append(sql.SQL("{} BETWEEN %s AND %s").format(ident))
            params.extend(_operands(field, column, value))
        else:
            raise ValueError(f"Unsupported filter operator {operator!r}")
    return clauses


def _build_logical(logical: LogicalFilter, resolver: ColumnResolver) -> Tuple[sql.Composable, List[Any]]:
    """Render an AND/OR/NOT node, recursing into each subfilter via ``_build``.

    Each present combinator becomes a parenthesized group; the groups are ANDed
    together. A null combinator is not used; an empty one raises.
    """
    params: List[Any] = []
    groups: List[sql.Composable] = []

    def add_group(joiner: sql.SQL, subfilters: List[WhereFilter]) -> None:
        if not subfilters:
            raise ValueError(_EMPTY_FILTER)
        parts: List[sql.Composable] = []
        for sub in subfilters:
            clause, sub_params = _build(sub, resolver)
            params.extend(sub_params)
            parts.append(clause)
        groups.append(sql.SQL("({})").format(joiner.join(parts)))

    if logical.AND is not None:
        add_group(sql.SQL(" AND "), logical.AND)
    if logical.OR is not None:
        add_group(sql.SQL(" OR "), logical.OR)
    if logical.NOT is not None:
        clause, sub_params = _build(logical.NOT, resolver)
        params.extend(sub_params)
        groups.append(sql.SQL("(NOT ({}))").format(clause))

    if not groups:
        raise ValueError(_EMPTY_FILTER)
    return sql.SQL(" AND ").join(groups), params


def _build_field_conditions(
    field_map: Dict[str, FilterOp], resolver: ColumnResolver
) -> Tuple[sql.Composable, List[Any]]:
    """Render a field -> condition map into ANDed comparison clauses."""
    if not field_map:
        raise ValueError(_EMPTY_FILTER)
    params: List[Any] = []
    clauses: List[sql.Composable] = []
    for field, condition in field_map.items():
        column = _resolve(field, resolver)
        try:
            rendered = _render_condition(field, column, condition, params)
        except ValidationError as error:
            raise ValueError(_refusal(field, error)) from error
        if not rendered:
            raise ValueError(
                f"The filter on {field!r} compares with nothing: it has no operator with a value. {_NULL_NOT_COMPARED}"
            )
        clauses.extend(rendered)
    return sql.SQL(" AND ").join(clauses), params


def _build(op: WhereFilter, resolver: ColumnResolver) -> Tuple[sql.Composable, List[Any]]:
    inner = op.root
    if isinstance(inner, LogicalFilter):
        return _build_logical(inner, resolver)
    # inner is Dict[str, FilterOp] (the only other member of the root union).
    return _build_field_conditions(inner, resolver)


def build_where_clause(
    op: Optional[WhereFilter], resolver: ColumnResolver
) -> Tuple[Optional[sql.Composable], List[Any]]:
    """Build a parameterized WHERE clause from a validated filter tree.

    Column names are emitted only as quoted SQL identifiers drawn from
    ``resolver``; unknown fields raise. Values are always bound as parameters.

    ``op is None`` (no ``where`` supplied) returns ``(None, [])``. A filter, a
    subfilter or a field's condition that resolves to no predicate (``{}``,
    ``{"AND": []}``, ``{"name": {"eq": null}}``) raises: dropped, it would leave
    the statement matching more rows than the filter names.
    """
    return (None, []) if op is None else _build(op, resolver)
