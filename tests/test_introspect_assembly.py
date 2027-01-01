"""Unit tests for introspection assembly: ``introspect_schema`` builds the
table/column/primary-key/kind structures and reconstructs (composite and
same-named) foreign keys from cursor result rows. The database cursor is stubbed.
"""

import re

import pytest

from schema_builders import column_row


class _FakeIntrospectCursor:
    def __init__(self, results):
        self._results = list(results)
        self._i = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, query, params=None):
        return None

    async def fetchall(self):
        result = self._results[self._i]
        self._i += 1
        return result


def _patch_introspect_cursor(monkeypatch, results):
    import tai42_mcp_dynamic_postgres.gen.schema.introspect as introspect_mod

    def fake_cursor(*args, **kwargs):
        return _FakeIntrospectCursor(results)

    monkeypatch.setattr(introspect_mod, "cursor", fake_cursor)


async def test_introspect_assembles_tables_pk_enum_kinds(monkeypatch):
    from tai42_mcp_dynamic_postgres.gen.schema.introspect import introspect_schema

    column_rows = [
        column_row("public", "t", "id", "integer", notnull=True, has_default=True),
        column_row("public", "t", "name", "text", collation='"C"'),
        column_row("public", "t", "feeling", "mood", is_enum=True),
        column_row("public", "t", "meta", "jsonb"),
        column_row("public", "t", "tags", "text[]"),
        column_row("public", "t", "created", "timestamp with time zone", has_default=True),
        column_row("public", "v_t", "id", "integer", kind="v"),
    ]
    pk_rows = [("public", "t", "id")]
    fk_rows = []
    _patch_introspect_cursor(monkeypatch, [column_rows, pk_rows, fk_rows])

    tables, fks = await introspect_schema()

    t = tables["public.t"]
    assert t.kind == "r"
    assert t.primary_key == ["id"]
    assert t.columns[0].declared_as == "integer"
    assert t.columns[1].declared_as == 'text COLLATE "C"'
    by_name = {c.name: c for c in t.columns}
    assert by_name["id"].has_default is True
    assert by_name["id"].nullable is False
    assert by_name["feeling"].python_type == "Optional[Given[str]]"  # enum
    assert by_name["meta"].form == "jsonb"
    assert by_name["meta"].python_type == "Optional[Given[Any]]"
    assert by_name["tags"].python_type == "Optional[Array[str]]"
    assert by_name["created"].has_default is True

    assert tables["public.v_t"].kind == "v"
    assert tables["public.v_t"].writable is False
    assert fks == []


async def test_introspect_assembles_composite_fk(monkeypatch):
    from tai42_mcp_dynamic_postgres.gen.schema.introspect import introspect_schema

    column_rows = [
        column_row("public", "t", "a", "integer", notnull=True),
        column_row("public", "t", "b", "integer", notnull=True),
    ]
    column_rows += [column_row("public", "p", name, "integer") for name in ("x", "y")]
    fk_rows = [
        ("fk1", "public", "t", "a", "public", "p", "x"),
        ("fk1", "public", "t", "b", "public", "p", "y"),
    ]
    _patch_introspect_cursor(monkeypatch, [column_rows, [], fk_rows])

    _, fks = await introspect_schema()
    assert ("public.t", ["a", "b"], "public.p", ["x", "y"]) in fks


async def test_introspect_separates_same_named_fks_on_different_tables(monkeypatch):
    # A constraint name is unique only per table in PostgreSQL, so two different
    # tables can each own a FK named ``parent_fk``. They must reconstruct as two
    # independent single-column keys, not merge into one corrupted composite key.
    from tai42_mcp_dynamic_postgres.gen.builders.select_joined_gen import SelectJoinedGen
    from tai42_mcp_dynamic_postgres.gen.schema.introspect import introspect_schema

    column_rows = [
        column_row("public", "parents", "id", "integer", notnull=True, has_default=True),
        column_row("public", "a", "id", "integer", notnull=True, has_default=True),
        column_row("public", "a", "parent_id", "integer"),
        column_row("public", "b", "id", "integer", notnull=True, has_default=True),
        column_row("public", "b", "parent_id", "integer"),
    ]
    pk_rows = [("public", "parents", "id"), ("public", "a", "id"), ("public", "b", "id")]
    # Both constraints share the name ``parent_fk`` but belong to different tables.
    fk_rows = [
        ("parent_fk", "public", "a", "parent_id", "public", "parents", "id"),
        ("parent_fk", "public", "b", "parent_id", "public", "parents", "id"),
    ]
    _patch_introspect_cursor(monkeypatch, [column_rows, pk_rows, fk_rows])

    _, fks = await introspect_schema()

    # Each table keeps its own single-column FK; neither is dropped or corrupted.
    assert ("public.a", ["parent_id"], "public.parents", ["id"]) in fks
    assert ("public.b", ["parent_id"], "public.parents", ["id"]) in fks
    assert len(fks) == 2

    # A join built from each FK references only that table's own columns.
    gen = SelectJoinedGen()
    cond_a = gen.join_conditions("public.a", "public.parents", fks)
    assert cond_a == [[(["public", "a", "parent_id"], ["public", "parents", "id"])]]
    cond_b = gen.join_conditions("public.b", "public.parents", fks)
    assert cond_b == [[(["public", "b", "parent_id"], ["public", "parents", "id"])]]


@pytest.mark.parametrize("bad", ["bad name", 'bad"name', "bad'name", "bad;name"])
@pytest.mark.parametrize(
    ("kind", "place", "owner"),
    [("schema", 0, ""), ("table", 1, " of schema 'public'"), ("column", 2, " of table 'public.t'")],
)
async def test_introspect_rejects_unsafe_identifier(monkeypatch, kind, place, owner, bad):
    from tai42_mcp_dynamic_postgres.gen.schema.introspect import introspect_schema

    names = ["public", "t", "id"]
    names[place] = bad
    schema, table, column = names
    _patch_introspect_cursor(monkeypatch, [[column_row(schema, table, column, "integer")], [], []])
    with pytest.raises(ValueError, match=re.escape(f"Unsupported {kind} name {bad!r}{owner}: ")):
        await introspect_schema()


@pytest.mark.parametrize("sql_type", ["tsvector", "tsvector[]", '"EventStatus"'])
async def test_a_type_without_a_mapping_is_an_error_that_names_the_column_and_a_way_out(monkeypatch, sql_type):
    from tai42_mcp_dynamic_postgres.gen.schema.introspect import introspect_schema

    _patch_introspect_cursor(monkeypatch, [[column_row("app", "docs", "body", sql_type)], [], []])
    with pytest.raises(ValueError, match=r"Column 'body' of table 'app.docs'.*REVOKE ALL.*GRANT SELECT \(id, name\)"):
        await introspect_schema()


async def test_keys_with_a_column_the_role_may_not_read_are_left_out(monkeypatch):
    from tai42_mcp_dynamic_postgres.gen.schema.introspect import introspect_schema

    column_rows = [
        column_row("app", "a", "id", "integer", readable=False),
        column_row("app", "a", "b_id", "integer"),
        column_row("app", "b", "id", "integer"),
    ]
    pk_rows = [("app", "a", "id"), ("app", "b", "id"), ("hidden", "c", "not safe")]
    fk_rows = [
        ("used", "app", "a", "b_id", "app", "b", "id"),
        ("unread", "app", "b", "id", "app", "a", "id"),
        ("hidden", "app", "a", "b_id", "hidden", "c", "not safe"),
    ]
    _patch_introspect_cursor(monkeypatch, [column_rows, pk_rows, fk_rows])
    tables, fks = await introspect_schema()
    assert {name: info.primary_key for name, info in tables.items()} == {"app.a": [], "app.b": ["id"]}
    assert fks == [("app.a", ["b_id"], "app.b", ["id"])]
