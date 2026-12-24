import pytest

from tai42_mcp_dynamic_postgres.gen.schema.introspect import _require_safe_identifier


@pytest.mark.parametrize(
    "name",
    ["id", "user_name", "Col123", "match", "type", "_", "_id", "__x", "from", "class", "import", "None"],
)
def test_valid_identifiers_pass(name):
    _require_safe_identifier("column", name)  # must not raise


@pytest.mark.parametrize(
    "name",
    [
        *(
            "",
            "1col",
            "café",
            "user-name",
            "first name",
            " id",
            "id ",
            "id\n",
            "a\tb",
            "a.b",
            "a\\b",
            "a{b}",
            "a(b)",
            "a#b",
        ),
        *('a"b', "a'b", "a`b", '"""', "a;b", ";", 'x"); import os; ("', "DROP TABLE x"),
    ],
)
@pytest.mark.parametrize("kind", ["schema", "table", "column"])
def test_invalid_identifiers_raise(kind, name):
    with pytest.raises(ValueError, match=f"Unsupported {kind} name"):
        _require_safe_identifier(kind, name)
