# Contributing to tai42-mcp-dynamic-postgres

`tai42-mcp-dynamic-postgres` generates **safe, scoped PostgreSQL DML tools** for
FastMCP agent systems: it introspects a database schema and emits one typed MCP
tool per DML operation per table. The rule that shapes everything: **the agent
never sees raw SQL.** Identifiers come from a validated allowlist and are emitted
as quoted `psycopg.sql.Identifier` values; values are always bound parameters.

## Ground rules

- **Security first.** This server's value is its scoped, injection-safe access to
  PostgreSQL. SQL identifiers must only ever be emitted as quoted
  `psycopg.sql.Identifier` values drawn from a validated allowlist — never
  interpolated as raw text. Values must always be bound parameters. Add a test
  for any new filter/order/operator path, including a rejection test.
- **Fail loudly.** Errors must propagate. Do not swallow exceptions, silently
  drop input, or fall back in a way that hides a failure.
- **Typed package** (`py.typed`). Pyright runs clean in strict mode over `src/` and `scripts/`.
- **Changes to the tool contract or CLI** (tool signatures, generated behavior,
  environment variables, flags) are called out explicitly in the PR description,
  since they affect how users integrate.
- Keep comments describing what the code does now, not its history.

## Layout

- `cli/main.py` — the console-script entry point and its flags.
- `core/app.py` — the FastMCP app assembly.
- `config/settings.py` — the environment-driven settings.
- `database/` — the psycopg connection and the shared query helpers.
- `gen/schema/` — schema introspection (`introspect.py`) and the codegen driver.
- `gen/builders/` — one generator per operation: `insert`, `select`,
  `select_joined`, `update`, `delete`.
- `gen/templates/` — the SQL statement templates the builders render.
- `gen/filters/`, `gen/order/` — the `WhereFilter` and ordering models plus their
  allowlist-checked SQL builders.
- `gen/vector.py`, `gen/column_values.py` — pgvector search support, and how a column's value is
  checked as the column's type and bound.
- `gen/joins.py` — the shape in which a generated joined select hands its columns and joins to its template.
- `gen/loader.py`, `gen/folder.py` — tool loading and the folder of a start's generated files.
- `src/tai42_mcp_dynamic_postgres/docs/` — the in-package plugin docs shipped in
  the wheel.
- `tests/` — unit tests, and the `integration`-marked tests against a real PostgreSQL.

## Naming

PyPI is a flat namespace with no owner in the path, so distributions carry the
`tai42-` prefix. A GitHub repository needs none, because the `tai42ai`
organisation already namespaces it: some are named `tai-<name>`, others, like this
one, carry the distribution's name. Import packages follow the distribution.

| Surface | Form |
| --- | --- |
| Distribution — PyPI, `pip install`, dependency pins | `tai42-<name>` |
| Import package | `tai42_<name>` |
| GitHub repository | `tai-<name>` or `tai42-<name>` |

So a dependency is always declared as `tai42-<name>`, whatever its repository is
named.

Some surfaces are deliberately neither, and must not be renamed: the `tai` CLI
command (`tai42` is an alias), the Prometheus metric namespace (`tai_tool_*`),
`TAI_*` environment variables, and the `tai-plugin.yml` descriptor filename.

## Dev

The project uses [uv](https://docs.astral.sh/uv/) and requires Python 3.13+.
All of these must pass before a PR is merged; CI runs them on every push.

```bash
uv sync --locked --python 3.13 --extra dev
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync pyright
uv run --no-sync lint-imports           # import layers
uv run --no-sync vulture                # unused code
python3 .tai42-lint/check_import_cycles.py  # circular imports
uv run --no-sync pytest --cov --cov-report=term-missing                 # unit tests
bash scripts/whole_repo_checks.sh       # duplicate names, guarded doors
uv run --no-sync pytest -m integration  # tests against a real PostgreSQL (needs Docker)
```

CI also scans for unused code with the tests left out, and for repeated code with jscpd on
`.tai42-lint/jscpd.json`. The files of `.tai42-lint/` are a copy of tai42-lint's and are never
edited by hand. A name that only a framework or the generated code reads goes into
`[tool.vulture]` of `pyproject.toml` with its reason.

`scripts/whole_repo_checks.sh` fails on anything it finds and says what to do about it.
`GOES_ON_BY_DESIGN` in `tests/test_every_door.py` names the error handlers that are right
to go on, each with its reason. A new package under `src/` gets its place in the layers of
`[tool.importlinter]` in `pyproject.toml`.

Before any commit, run a secret scan over `src/` and `tests/` (e.g.
`detect-secrets scan`).

## License

By contributing you agree your contributions are licensed under Apache-2.0.
