import re

import pytest

from schema_builders import col, schema, table, users_and_orgs
from tai42_mcp_dynamic_postgres.gen.builders.delete_gen import DeleteGen
from tai42_mcp_dynamic_postgres.gen.builders.insert_gen import InsertGen
from tai42_mcp_dynamic_postgres.gen.builders.select_gen import SelectGen
from tai42_mcp_dynamic_postgres.gen.builders.select_joined_gen import SelectJoinedGen
from tai42_mcp_dynamic_postgres.gen.builders.update_gen import UpdateGen

USERS = table(
    "public.users",
    [
        col("id", "int", has_default=True),
        col("name", "Optional[str]"),
        col("org_id", "Optional[int]"),
    ],
    pk=["id"],
)
ORGS = table(
    "public.orgs",
    [col("id", "int", has_default=True), col("title", "Optional[str]")],
    pk=["id"],
)
TABLES = schema(USERS, ORGS)
FKS = [("public.users", ["org_id"], "public.orgs", ["id"])]


def generated(gen, tables=TABLES, fks=FKS):
    code = "".join(gen.generate_tools(tables, fks))
    compile(code, "<gen>", "exec")  # SyntaxError if invalid
    return code


def assert_joins(code, *joins):
    """Check that the one joined tool of ``code`` hands exactly ``joins`` to the runtime helper."""
    assert f"\n        {list(joins)!r},\n        where,\n" in code


def test_all_generators_compile():
    for gen in (
        SelectGen(),
        InsertGen(),
        UpdateGen(),
        DeleteGen(),
        SelectJoinedGen([["public.users", "public.orgs"]]),
    ):
        generated(gen)


@pytest.mark.parametrize(
    "gen",
    [
        SelectGen(),
        InsertGen(),
        UpdateGen(),
        DeleteGen(),
        SelectJoinedGen([["public.users", "public.orgs"]]),
    ],
)
def test_generated_tools_carry_postgres_tag(gen):
    assert '@mcp_app.tool(tags={"postgres"})' in generated(gen)


def test_select_passes_full_column_allowlist():
    code = generated(SelectGen(ignore_columns=["id"]))
    # id excluded from returned model but still allowed for WHERE/ORDER BY.
    assert (
        "\nCOLUMNS_select_public_users = {'id': ColumnValue(int), 'name': ColumnValue(Optional[str]), "
        "'org_id': ColumnValue(Optional[int])}\n"
    ) in code
    assert 'select_tmpl("public.users", COLUMNS_select_public_users, where' in code


def test_select_projection_excludes_ignored_columns():
    code = generated(SelectGen(ignore_columns=["id"]))
    # The SQL projection lists only exposed columns, so ignored ones are never
    # fetched from the database (not merely dropped from the returned model).
    assert "select_columns=['name', 'org_id']" in code


def test_select_all_columns_ignored_skips_tool():
    # Every column ignored -> empty projection and empty Row model; the tool
    # would raise on every call, so skip it like insert/update do.
    notes = table("public.notes", [col("id", "int", has_default=True), col("body", "Optional[str]")], pk=["id"])
    gen = SelectGen(ignore_columns=["id", "body"])
    assert gen.generate_tool(notes) is None
    code = generated(gen, tables=schema(notes), fks=[])
    assert "async def select_" not in code


def test_select_joined_all_columns_ignored_skips_tool():
    # Every projected column ignored -> empty SELECT list and empty Row model;
    # skip the dead joined tool like the single-table select does.
    tables, fks = users_and_orgs()
    gen = SelectJoinedGen([["public.users", "public.orgs"]], ignore_columns=["id", "org_id"])
    assert gen.generate_join_tool(["public.users", "public.orgs"], tables, fks) is None
    code = generated(gen, tables=tables, fks=fks)
    assert "async def select_joined_" not in code


def test_insert_names_the_fields_of_a_row_and_no_order():
    assert (
        "params: List of `InsertRow_public_users` objects, one per row, with the fields: name, org_id\n"
        in generated(InsertGen())
    )


def test_select_tool_exposes_offset():
    assert "offset: Optional[int] = None" in generated(SelectGen())


def test_delete_default_blocks_unfiltered():
    assert "allow_unfiltered=False" in generated(DeleteGen())


def test_delete_allow_unfiltered_flag():
    assert "allow_unfiltered=True" in generated(DeleteGen(allow_unfiltered=True))


def test_update_default_blocks_unfiltered():
    assert "allow_unfiltered=False" in generated(UpdateGen())


def test_update_allow_unfiltered_flag():
    assert "allow_unfiltered=True" in generated(UpdateGen(allow_unfiltered=True))


def test_insert_ignore_columns_excluded_from_model():
    code = generated(InsertGen(ignore_columns=["id"]))
    input_model = code.split("class InsertRow_", 1)[1].split("\n\n")[0]
    assert "column_id:" not in input_model


def test_insert_takes_a_null_only_for_a_column_that_may_hold_one():
    tbl = schema(
        table(
            "public.t",
            [
                col("id", "int"),
                col("at", "Timestamp", has_default=True),
                col("note", "Optional[str]"),
                col("held", "Optional[int]", nullable=False),
            ],
            pk=["id"],
        )
    )
    code = generated(InsertGen(), tables=tbl, fks=[])
    assert (
        '    column_id: int = Field(alias="id")\n'
        '    column_at: Timestamp = Field(default_factory=lambda: None, alias="at")\n'
        '    column_note: Optional[str] = Field(default_factory=lambda: None, alias="note")\n'
        '    column_held: int = Field(alias="held")\n'
    ) in code


def test_update_takes_a_null_only_for_a_column_that_may_hold_one():
    tbl = schema(table("public.t", [col("n", "int"), col("note", "Optional[str]")]))
    assert (
        '    column_n: int = Field(default_factory=lambda: None, alias="n")\n'
        '    column_note: Optional[str] = Field(default_factory=lambda: None, alias="note")\n'
    ) in generated(UpdateGen(), tables=tbl, fks=[])


def test_insert_all_columns_ignored_skips_tool():
    # An all-columns-ignored table has no column an INSERT could name.
    tbl = schema(table("public.notes", [col("id", "int", has_default=True), col("body", "Optional[str]")], pk=["id"]))
    code = generated(InsertGen(ignore_columns=["id", "body"]), tables=tbl, fks=[])
    assert "async def insert_" not in code


def test_insert_pk_missing_from_columns_raises():
    # A PK column absent from the introspected columns signals inconsistent
    # introspection: fail loudly instead of widening the return type to Any.
    tbl = schema(table("public.t", [col("name", "Optional[str]")], pk=["ghost"]))
    with pytest.raises(ValueError, match="Primary-key column 'ghost'"):
        generated(InsertGen(ignore_columns=[]), tables=tbl, fks=[])


def test_insert_returns_the_actual_key_as_a_row_of_its_columns():
    tbl = schema(table("public.acct", [col("code", "str"), col("name", "Optional[str]")], pk=["code"]))
    code = generated(InsertGen(ignore_columns=[]), tables=tbl, fks=[])
    assert "class InsertedRow_public_acct(BaseModel):" in code
    assert '    column_code: str = Field(alias="code")\n' in code
    assert "key=InsertedRow_public_acct)" in code
    assert "-> List[InsertedRow_public_acct]:" in code


def test_insert_returns_a_composite_key_as_one_row():
    tbl = schema(table("public.link", [col("a", "int"), col("b", "int"), col("c", "str")], pk=["b", "a"]))
    code = generated(InsertGen(ignore_columns=[]), tables=tbl, fks=[])
    assert '    column_b: int = Field(alias="b")\n    column_a: int = Field(alias="a")\n' in code
    assert "-> List[InsertedRow_public_link]:" in code


def test_insert_no_pk_returns_int():
    tbl = schema(table("public.log", [col("msg", "Optional[str]")], pk=[]))
    code = generated(InsertGen(ignore_columns=[]), tables=tbl, fks=[])
    assert "key=None)" in code
    assert "InsertedRow" not in code
    assert "-> int:" in code


def test_insert_gives_the_type_and_form_of_each_column_it_writes():
    tbl = schema(
        table("public.doc", [col("id", "int", has_default=True), col("meta", "Optional[Any]", form="json")], pk=["id"])
    )
    code = generated(InsertGen(ignore_columns=["id"]), tables=tbl, fks=[])
    assert "COLUMNS_insert_public_doc = {'meta': ColumnValue(Optional[Any], 'json')}\n" in code


def test_update_all_columns_ignored_skips_tool():
    # Every updatable column ignored -> the tool could never set a field and
    # would always raise at call time; skip it like insert does.
    tbl = schema(table("public.notes", [col("id", "int", has_default=True), col("body", "Optional[str]")], pk=["id"]))
    code = generated(UpdateGen(ignore_columns=["id", "body"]), tables=tbl, fks=[])
    assert "async def update_" not in code


def test_update_gives_the_columns_it_filters_by_and_those_it_writes():
    tbl = schema(
        table("public.doc", [col("id", "int", has_default=True), col("meta", "Optional[Any]", form="json")], pk=["id"])
    )
    code = generated(UpdateGen(ignore_columns=["id"]), tables=tbl, fks=[])
    meta = "'meta': ColumnValue(Optional[Any], 'json')"
    assert (
        f"COLUMNS_update_public_doc = {{'id': ColumnValue(int), {meta}}}\nWRITTEN_update_public_doc = {{{meta}}}\n"
        in code
    )


@pytest.mark.parametrize(
    ("ignore", "has_default", "offered"),
    [(None, True, False), (None, False, True), (["id"], False, False), (["name"], True, True)],
)
def test_insert_leaves_out_an_id_the_database_fills_or_the_columns_it_is_told(ignore, has_default, offered):
    tbl = schema(table("public.t", [col("id", "str", has_default=has_default), col("name", "str")], pk=["id"]))
    code = generated(InsertGen(ignore), tables=tbl, fks=[])
    input_model = code.split("class InsertRow_public_t(BaseModel):")[1].split("\n\n")[0]
    assert ("column_id:" in input_model) is offered


def test_each_verb_has_the_columns_the_role_may_use_with_it():
    tbl = schema(
        table(
            "public.t",
            [
                col("id", "int", insertable=False, updatable=False),
                col("name", "str", updatable=False),
                col("state", "str", insertable=False),
                col("secret", "str", readable=False),
            ],
        )
    )
    fields = {
        gen.prefix: re.findall(r"column_(\w+):", generated(gen, tables=tbl, fks=[]))
        for gen in (SelectGen(), InsertGen(), UpdateGen())
    }
    assert fields == {"select": ["id", "name", "state"], "insert": ["name", "secret"], "update": ["state", "secret"]}
    # A filter reads the columns it names.
    for gen in (SelectGen(), UpdateGen(), DeleteGen()):
        columns = "{'id': ColumnValue(int), 'name': ColumnValue(str), 'state': ColumnValue(str)}"
        assert f"COLUMNS_{gen.prefix}_public_t = {columns}\n" in generated(gen, tables=tbl, fks=[])


@pytest.mark.parametrize(
    ("columns", "may_delete", "allow_unfiltered", "tools"),
    [
        ([col("a", "int", insertable=False, updatable=False)], False, True, ["select"]),
        ([col("a", "int", readable=False, updatable=False)], False, True, ["insert"]),
        # With no column to filter by, a call can only mean every row.
        ([col("a", "int", readable=False, insertable=False)], True, False, []),
        ([col("a", "int", readable=False, insertable=False)], True, True, ["update", "delete"]),
        ([], True, False, []),
        ([], True, True, ["delete"]),
        ([col("a", "int", insertable=False, updatable=False)], True, False, ["select", "delete"]),
    ],
)
def test_a_verb_the_role_may_not_use_has_no_tool(columns, may_delete, allow_unfiltered, tools):
    tbl = schema(table("public.t", columns, may_delete=may_delete))
    writes = (gen(allow_unfiltered=allow_unfiltered) for gen in (UpdateGen, DeleteGen))
    gens = (SelectGen(), InsertGen(), *writes)
    assert [gen.prefix for gen in gens if "async def" in generated(gen, tables=tbl, fks=[])] == tools


def test_views_get_no_write_tools_but_do_get_select():
    view = table("public.v_users", [col("id", "int"), col("name", "Optional[str]")], kind="v")
    tbl = schema(view)
    assert "async def insert_" not in generated(InsertGen(), tables=tbl, fks=[])
    assert "async def update_" not in generated(UpdateGen(), tables=tbl, fks=[])
    assert "async def delete_" not in generated(DeleteGen(), tables=tbl, fks=[])
    assert "async def select_public_v_users" in generated(SelectGen(), tables=tbl, fks=[])


@pytest.mark.parametrize("gen", [InsertGen(), UpdateGen(), DeleteGen()], ids=lambda gen: gen.prefix)
def test_partitioned_table_gets_write_tools(gen):
    part = table("public.events", [col("id", "int", has_default=True), col("k", "Optional[str]")], pk=["id"], kind="p")
    tbl = schema(part)
    assert f"async def {gen.prefix}_public_events" in generated(gen, tables=tbl, fks=[])


def test_join_schema_qualified_aliases():
    code = generated(SelectJoinedGen([["public.users", "public.orgs"]]))
    # Aliases are schema-qualified (schema_table_column) to avoid collisions.
    assert "public_users_id" in code
    assert "public_orgs_id" in code


def test_join_embeds_structured_condition_not_raw_sql():
    code = generated(SelectJoinedGen([["public.users", "public.orgs"]]))
    # No raw f-string JOIN SQL; the identifier parts are embedded as data.
    assert "LEFT JOIN public.orgs ON" not in code
    org_id = ["public", "users", "org_id"]
    assert_joins(code, (["public", "orgs"], [([(org_id, ["public", "orgs", "id"])], [org_id], ["integer"])]))


def test_composite_foreign_key_join():
    tables = schema(
        table("public.a", [col("k1", "int"), col("k2", "int")]),
        table("public.b", [col("k1", "int"), col("k2", "int")]),
    )
    fks = [("public.a", ["k1", "k2"], "public.b", ["k1", "k2"])]
    code = generated(SelectJoinedGen([["public.a", "public.b"]]), tables=tables, fks=fks)
    pairs = [(["public", "a", key], ["public", "b", key]) for key in ("k1", "k2")]
    assert_joins(code, (["public", "b"], [(pairs, [], ["integer", "integer"])]))


def test_a_join_says_its_key_and_the_start_warns_of_another_one(caplog):
    tables = schema(
        table("public.o", [col("left_id", "int"), col("right_id", "int")]),
        table("public.a", [col("id", "int")], pk=["id"]),
    )
    fks = [("public.o", ["left_id"], "public.a", ["id"]), ("public.o", ["right_id"], "public.a", ["id"])]
    gen = SelectJoinedGen([["public.o", "public.a"]])
    assert "Joined on: public.o.left_id = public.a.id." in generated(gen, tables=tables, fks=fks)
    (record,) = caplog.records
    assert "public.o.right_id = public.a.id" in record.getMessage()

    caplog.clear()
    generated(gen, tables=tables, fks=fks[:1])
    assert caplog.records == []


@pytest.mark.parametrize("group", [["o", "public.a"], ["public.a", "o"], ["public.a", "public.unread"]])
def test_a_join_of_a_table_that_cannot_be_read_says_how_tables_are_named(group):
    unread = table("public.unread", [col("id", "int", readable=False)])
    tables = schema(table("public.a", [col("id", "int")]), unread)
    with pytest.raises(ValueError, match=r"has no select tool\. A table is named with its schema"):
        SelectJoinedGen([group]).generate_tools(tables, [])


def test_join_reverse_fk_direction():
    # FK declared as orgs -> users still joins when users is listed first.
    fks = [("public.orgs", ["owner_id"], "public.users", ["id"])]
    tables = schema(
        table("public.users", [col("id", "int", has_default=True)], pk=["id"]),
        table("public.orgs", [col("id", "int", has_default=True), col("owner_id", "Optional[int]")], pk=["id"]),
    )
    code = generated(SelectJoinedGen([["public.users", "public.orgs"]]), tables=tables, fks=fks)
    assert_joins(
        code, (["public", "orgs"], [([(["public", "orgs", "owner_id"], ["public", "users", "id"])], [], ["integer"])])
    )


def three_joined(*fks, order="abc", b_a_id="integer", c_a_id="integer"):
    """Return the code of the join of ``public.a``, ``b`` and ``c``, in ``order``, over the keys ``fks``.

    ``b_a_id`` and ``c_a_id`` are what the ``a_id`` of ``b`` and of ``c`` is declared as.
    """
    tables = schema(
        table("public.a", [col("id", "int")], pk=["id"]),
        table("public.b", [col("id", "int"), col("a_id", "Optional[int]", declared_as=b_a_id)], pk=["id"]),
        table(
            "public.c",
            [col("id", "int"), col("a_id", "Optional[int]", declared_as=c_a_id), col("b_id", "Optional[int]")],
            pk=["id"],
        ),
    )
    return generated(SelectJoinedGen([[f"public.{name}" for name in order]]), tables=tables, fks=list(fks))


B_TO_A = ("public.b", ["a_id"], "public.a", ["id"])
C_TO_A = ("public.c", ["a_id"], "public.a", ["id"])
C_TO_B = ("public.c", ["b_id"], "public.b", ["id"])
B_ON_A = [(["public", "b", "a_id"], ["public", "a", "id"])]
C_ON_A = [(["public", "c", "a_id"], ["public", "a", "id"])]
C_ON_B = [(["public", "c", "b_id"], ["public", "b", "id"])]


def test_join_three_tables():
    assert_joins(
        three_joined(B_TO_A, C_TO_B),
        (["public", "b"], [(B_ON_A, [], ["integer"])]),
        (["public", "c"], [(C_ON_B, [["public", "b", "id"]], ["integer"])]),
    )


def test_a_joined_table_has_its_key_with_every_table_before_it_and_the_columns_that_may_be_null():
    assert_joins(
        three_joined(B_TO_A, C_TO_A, C_TO_B),
        (["public", "b"], [(B_ON_A, [], ["integer"])]),
        (["public", "c"], [(C_ON_A, [], ["integer"]), (C_ON_B, [["public", "b", "id"]], ["integer"])]),
    )


@pytest.mark.parametrize("of_b", ["integer", "bigint"])
@pytest.mark.parametrize("of_c", ["integer", 'text COLLATE "C"'])
def test_each_key_of_a_table_has_what_the_column_of_the_table_before_it_is_declared_as(of_b, of_c):
    assert_joins(
        three_joined(B_TO_A, C_TO_A, C_TO_B, order="bca", b_a_id=of_b, c_a_id=of_c),
        (["public", "c"], [(C_ON_B, [], ["integer"])]),
        (
            ["public", "a"],
            [(B_ON_A, [["public", "b", "a_id"]], [of_b]), (C_ON_A, [["public", "c", "a_id"]], [of_c])],
        ),
    )


def test_a_join_says_every_key_of_a_table_that_has_several():
    assert (
        "Joined on: public.b.a_id = public.a.id, public.c.a_id = public.a.id, public.c.b_id = public.b.id.\n"
        in three_joined(B_TO_A, C_TO_A, C_TO_B)
    )


def test_join_table_not_in_schema_raises():
    with pytest.raises(ValueError, match=r"ghost'.*public\.events"):
        SelectJoinedGen([["public.users", "public.ghost"]]).generate_tools(
            schema(USERS), [("public.users", ["org_id"], "public.ghost", ["id"])]
        )


def test_join_alias_collision_raises():
    # The same table listed twice produces duplicate aliases.
    users = table("public.users", [col("id", "int", has_default=True), col("name", "Optional[str]")], pk=["id"])
    tables = schema(users)
    fks = [("public.users", ["id"], "public.users", ["id"])]
    with pytest.raises(ValueError, match="collision"):
        SelectJoinedGen([["public.users", "public.users"]]).generate_tools(tables, fks)


def test_join_requires_two_tables():
    with pytest.raises(ValueError, match="at least two tables"):
        SelectJoinedGen([["public.users"]]).generate_tools(TABLES, FKS)


def test_join_requires_foreign_key():
    tables = schema(table("public.a", [col("id", "int")]), table("public.b", [col("id", "int")]))
    with pytest.raises(ValueError, match=r"No foreign key relationship.*may not SELECT"):
        SelectJoinedGen([["public.a", "public.b"]]).generate_tools(tables, [])
