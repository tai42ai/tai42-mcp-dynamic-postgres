"""pgvector distance operators and text-literal rendering."""

from psycopg import sql

# pgvector distance operators by metric name.
KNN_OPS: dict[str, sql.SQL] = {
    "l2": sql.SQL("<->"),
    "inner_product": sql.SQL("<#>"),
    "cosine": sql.SQL("<=>"),
}


def vector_literal(items: list[float] | list[str]) -> str:
    """Render the numbers of a vector, or their texts, as a pgvector text literal, e.g. ``[1.0,2.0]``."""
    return "[" + ",".join(map(str, items)) + "]"
