"""The shape in which a generated ``select_joined`` tool hands its columns and joins to the runtime helper."""

# A select item as (identifier_parts, alias), e.g. (["public", "users", "id"], "public_users_id").
SelectItem = tuple[list[str], str]
# A single join predicate as (left_identifier_parts, right_identifier_parts),
# e.g. (["public", "users", "org_id"], ["public", "orgs", "id"]).
JoinCondition = tuple[list[str], list[str]]
# One foreign key as (its predicates, the columns of the earlier table among them that a row may hold null, and what the
# earlier table's column of each predicate is declared as). The null-able columns are all of them where that table is
# itself left-joined, and the ones whose values may be null where it is the first table of the group; with none, the key
# holds in every joined row.
JoinKey = tuple[list[JoinCondition], list[list[str]], list[str]]
# A join step as (join_table_parts, [keys...]), a key per table before it that one relates it to.
JoinStep = tuple[list[str], list[JoinKey]]


def own_and_earlier(table_parts: list[str], predicates: list[JoinCondition]) -> list[JoinCondition]:
    """Return each predicate with the column of the joined table first and that of the earlier one second."""
    return [(left, right) if left[:-1] == table_parts else (right, left) for left, right in predicates]
