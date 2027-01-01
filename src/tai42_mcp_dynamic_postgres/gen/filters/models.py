"""Pydantic models describing the WHERE-filter payload accepted by generated tools."""

from typing import Any, Literal, cast

from pydantic import BaseModel, Field, RootModel, model_validator


class KnnOp(BaseModel):
    """Keeps the rows whose distance to the query vector is below the threshold.

    The distance of ``inner_product`` is the negative of the inner product: a threshold of -0.8 keeps the rows
    whose inner product is above 0.8.
    """

    model_config = {"extra": "forbid"}

    query: list[float]
    distance: Literal["l2", "inner_product", "cosine"] = "l2"
    threshold: float


class FilterOp(BaseModel):
    """The comparison, membership, range, null, and KNN operators for one field."""

    model_config = {"extra": "forbid"}

    eq: Any | None = None  # Equal
    ne: Any | None = None  # Not equal
    gt: Any | None = None  # Greater than
    gte: Any | None = None  # Greater than or equal
    lt: Any | None = None  # Less than
    lte: Any | None = None  # Less than or equal

    # The value is bound verbatim; no wildcards are added. Include % / _ yourself.
    like: str | None = None  # LIKE <value>
    not_like: str | None = None  # NOT LIKE <value>
    ilike: str | None = None  # ILIKE <value> (PostgreSQL only)
    not_ilike: str | None = None  # NOT ILIKE <value> (PostgreSQL only)

    in_: list[Any] | None = Field(default=None, alias="in", min_length=1)  # IN (...)
    not_in: list[Any] | None = Field(default=None, min_length=1)  # NOT IN (...)

    between: list[Any] | None = Field(default=None, min_length=2, max_length=2)  # BETWEEN [x, y]
    is_null: bool | None = None  # IS NULL / IS NOT NULL

    knn: KnnOp | None = None  # Vector KNN operator


class LogicalFilter(BaseModel):
    """AND/OR/NOT combinators over nested :class:`WhereFilter` values."""

    model_config = {"extra": "forbid"}

    AND: list["WhereFilter"] | None = None
    OR: list["WhereFilter"] | None = None
    NOT: "WhereFilter | None" = None


class WhereFilter(RootModel[LogicalFilter | dict[str, FilterOp]]):
    """A filter that is either a logical combinator or a map of field to operators."""

    model_config = {
        "json_schema_extra": {
            "description": (
                "Logical filters (AND/OR/NOT) or direct field filters "
                "(e.g., { 'field': { 'eq': value, 'in': [values], ... } })"
            )
        }
    }

    @model_validator(mode="before")
    @classmethod
    def reject_mixed_logical_and_field(cls, data: Any) -> Any:
        """Reject an object mixing logical keys with field filters at the same level."""
        # A filter is either logical (AND/OR/NOT) or field filters, never both. The logical
        # member of the union refuses a mix without saying what is wrong; the map of fields
        # takes one where what stands under the logical key reads as operators.
        if isinstance(data, dict):
            data = cast("dict[str, Any]", data)
            keys = set(data.keys())
            logical = {"AND", "OR", "NOT"} & keys
            if logical and len(keys) > len(logical):
                fields = keys - logical
                raise ValueError(
                    f"Cannot mix logical keys {logical} with field filters {fields} in the "
                    "same object; nest the field filters inside the logical operator instead."
                )
        return data

    @model_validator(mode="after")
    def check_reserved_keys(self):
        """Reject direct field filters that use the reserved AND/OR/NOT names as fields."""
        if isinstance(self.root, dict):
            reserved = {"AND", "OR", "NOT"}
            intersecting = reserved.intersection(self.root.keys())
            if intersecting:
                raise ValueError(f"Cannot use reserved keys {intersecting} as field names in direct filters")
        return self


LogicalFilter.model_rebuild()
