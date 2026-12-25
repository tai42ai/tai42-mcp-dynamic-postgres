# tai42-mcp-dynamic-postgres

[![CI](https://github.com/tai42ai/tai42-mcp-dynamic-postgres/actions/workflows/ci.yml/badge.svg)](https://github.com/tai42ai/tai42-mcp-dynamic-postgres/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://github.com/tai42ai/tai42-mcp-dynamic-postgres/blob/main/LICENSE)

Schema-driven generator for **safe, scoped PostgreSQL DML tools** in
[FastMCP](https://github.com/jlowin/fastmcp) agent systems.

Point it at a PostgreSQL database and it introspects the schema and generates one
typed MCP tool per DML operation per table — `insert`, `select`, `update`,
`delete`, plus optional `select_joined`. The agent gets exactly those tools and
nothing else: no raw SQL, no schema changes, no tool for a table or an operation
the PostgreSQL role it connects as has no right to.

## Why

Giving an agent database access usually means choosing between read-only access
or risking that the agent runs arbitrary SQL and changes data or settings you
never intended. This project gives you a controlled middle ground: a fixed set
of generated, validated, parameterized tools scoped to the tables, columns and
operations you grant that role.

## What it does

- Introspects what the connected role may use of your schema (tables, columns, types,
  foreign keys, `pgvector`).
- Generates a FastMCP tool per DML operation per table, each with a dedicated
  Pydantic input model derived from the table.
- Supports rich, **injection-safe** filtering (`WhereFilter`) and ordering,
  including vector KNN search.
- Excludes chosen columns from generated tool inputs (e.g. `id`, `created_at`).
- Exposes only the generated tools — never raw SQL or DDL.

## Security model

> [!IMPORTANT]
> The generated tool layer controls *which operations exist*; the PostgreSQL
> role you connect as controls *what those operations can physically do*.
> **Connect as a dedicated least-privilege role, never a superuser.**
> Read [SECURITY.md](https://github.com/tai42ai/tai42-mcp-dynamic-postgres/blob/main/SECURITY.md) before deploying.

Highlights, in full detail in [SECURITY.md](https://github.com/tai42ai/tai42-mcp-dynamic-postgres/blob/main/SECURITY.md):

- Filter/order field names are validated against real columns and emitted only
  as quoted identifiers; values are always bound parameters. There is no path
  for SQL injection through field names.
- `update`/`delete` require a `WHERE` filter unless the server is started with
  `--allow-unfiltered`.
- The tool layer does **not** provide row-level scoping. Use PostgreSQL
  Row-Level Security and `GRANT`/`REVOKE` for that.

## Installation

Requires **Python 3.13+**. Install from PyPI into the environment that runs the
server, or run it without installing:

```bash
uv add tai42-mcp-dynamic-postgres
uvx tai42-mcp-dynamic-postgres   # run it without installing
```

Or from source — clone this repo and add it as an editable dependency, or run
the clone with `uvx`:

```bash
git clone https://github.com/tai42ai/tai42-mcp-dynamic-postgres   # next to your app checkout
cd /path/to/your/app
uv add --editable ../tai42-mcp-dynamic-postgres
uvx --from ../tai42-mcp-dynamic-postgres tai42-mcp-dynamic-postgres
```

## Documentation

Full reference — every connection and pooling variable, the CLI scoping flags,
stdio and HTTP transport wiring, the generated-tool surface, `WhereFilter`
filtering, and pgvector search — lives on the plugin's
[documentation page](https://github.com/tai42ai/tai42-mcp-dynamic-postgres/blob/main/src/tai42_mcp_dynamic_postgres/docs/index.mdx).
See also [SECURITY.md](https://github.com/tai42ai/tai42-mcp-dynamic-postgres/blob/main/SECURITY.md) before deploying.

## Development

See [CONTRIBUTING.md](https://github.com/tai42ai/tai42-mcp-dynamic-postgres/blob/main/CONTRIBUTING.md) for the layout, the set-up and the checks to run.

## License

Apache-2.0. See `LICENSE` and `NOTICE`.
