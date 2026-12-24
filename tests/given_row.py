"""A row as a generated tool hands it to the insert's runtime helper."""

from typing import Any

from pydantic import create_model


def given_row(*left_out, **values):
    """Return a row whose caller gave ``values`` and none of the columns ``left_out``, which its model has too."""
    return create_model("Row", **dict.fromkeys((*left_out, *values), (Any, None)))(**values)
