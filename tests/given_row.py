"""A row as a generated tool hands it to the insert's runtime helper."""

from typing import Any

from pydantic import ConfigDict, create_model


def given_row(columns, **values):
    """Return a row with a field per column of ``columns`` and no other, whose caller gave ``values``."""
    fields: dict[str, Any] = dict.fromkeys(columns, (Any, None))
    return create_model("Row", __config__=ConfigDict(extra="forbid"), **fields)(**values)
