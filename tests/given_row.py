"""A row as a generated tool hands it to the insert's runtime helper."""

from typing import Any

from pydantic import create_model


def given_row(**values):
    """Return a row model whose caller gave ``values`` and no other column."""
    return create_model("Row", **dict.fromkeys(values, (Any, None)))(**values)
