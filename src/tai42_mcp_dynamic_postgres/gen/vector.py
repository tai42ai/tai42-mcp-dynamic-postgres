"""pgvector distance operators and text-literal rendering."""

from typing import Dict, List, Union

from psycopg import sql

# pgvector distance operators by metric name.
KNN_OPS: Dict[str, sql.SQL] = {
    "l2": sql.SQL("<->"),
    "inner_product": sql.SQL("<#>"),
    "cosine": sql.SQL("<=>"),
}


def vector_literal(items: Union[List[float], List[str]]) -> str:
    """Render the numbers of a vector, or their texts, as a pgvector text literal, e.g. ``[1.0,2.0]``."""
    return "[" + ",".join(map(str, items)) + "]"
