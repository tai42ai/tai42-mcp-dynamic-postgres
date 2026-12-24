"""The shape in which a generated ``select_joined`` tool hands its columns and joins to the runtime helper."""

from typing import List, Tuple

# A select item as (identifier_parts, alias), e.g. (["public", "users", "id"], "public_users_id").
SelectItem = Tuple[List[str], str]
# A single join predicate as (left_identifier_parts, right_identifier_parts),
# e.g. (["public", "users", "org_id"], ["public", "orgs", "id"]).
JoinCondition = Tuple[List[str], List[str]]
# The predicates of one foreign key.
JoinKey = List[JoinCondition]
# A join step as (join_table_parts, [keys...]), a key per table before it that one relates it to.
JoinStep = Tuple[List[str], List[JoinKey]]
