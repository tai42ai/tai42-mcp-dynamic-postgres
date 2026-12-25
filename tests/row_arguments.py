"""The row arguments of the select runtime helpers, by name."""


def row_arguments(*, where=None, order_by=None, limit=None, offset=None, model=None):
    """Return the arguments in the order a generated tool passes them."""
    return where, order_by, limit, offset, model
