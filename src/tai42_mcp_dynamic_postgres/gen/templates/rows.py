"""The rows a query returns, their values named: as a row model or as dicts."""

from typing import Any, List, Optional, Sequence, Type


def rows_as(fields: Sequence[str], rows: Sequence[Sequence[Any]], model: Optional[Type[Any]]) -> List[Any]:
    """Return each of ``rows``, its values named by ``fields`` in the order the query projects them, as a ``model``.

    Without a ``model`` each row is a dict.
    """
    named = [dict(zip(fields, row, strict=True)) for row in rows]
    if model is None:
        return named
    return [model(**row) for row in named]
