"""Click entry point that generates the tools and runs the MCP server."""

import asyncio
import logging
import os
import signal
import socket
import sys
from collections.abc import Coroutine, Generator
from contextlib import contextmanager
from typing import Any, Literal, Optional, Tuple

import click

from tai42_mcp_dynamic_postgres.config.settings import InvalidSettingsError, postgres_settings
from tai42_mcp_dynamic_postgres.core.app import mcp_app
from tai42_mcp_dynamic_postgres.database.connection import close_connection_pool, get_async_connection
from tai42_mcp_dynamic_postgres.gen.loader import load_dynamic_tools

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# The exit code of a process that SIGINT ended, as a shell gives it.
INTERRUPTED = 130

TransportName = Literal["stdio", "http", "sse", "streamable-http"]


async def _serve(transport: TransportName, **address: Any) -> None:
    """Serve until the client or a signal ends it.

    A cancellation cancels the server and does not wait for it: over stdio its read of stdin blocks a thread that only
    the client's next line, or its end, sets free. Over HTTP uvicorn takes a signal, shuts down and raises it again.
    """
    serving = asyncio.ensure_future(mcp_app.run_async(transport=transport, **address))
    try:
        await asyncio.shield(serving)
    finally:
        serving.cancel()


@contextmanager
def _woken_by_signals() -> Generator[None]:
    """Have every signal wake the loop.

    Python only notes a signal that comes just before the loop sleeps, and runs its handler at the loop's next event.
    """
    loop, (woken, waker) = asyncio.get_running_loop(), socket.socketpair()
    with woken, waker:
        woken.setblocking(False)
        waker.setblocking(False)
        loop.add_reader(woken, woken.recv, 4096)
        before = signal.set_wakeup_fd(waker.fileno())
        try:
            yield
        finally:
            signal.set_wakeup_fd(before)
            loop.remove_reader(woken)


async def _until_terminated(running: Coroutine[Any, Any, Optional[int]]) -> Optional[int]:
    """Await ``running``; SIGTERM cancels it, as an interrupt does.

    Without a handler the signal ends the process on the spot, or does nothing to the first process of a container.
    """
    loop, task = asyncio.get_running_loop(), asyncio.ensure_future(running)

    def terminate(_signal: int, _frame: Any) -> None:
        loop.call_soon_threadsafe(task.cancel)

    before = signal.signal(signal.SIGTERM, terminate)
    try:
        with _woken_by_signals():
            return await task
    finally:
        signal.signal(signal.SIGTERM, before)


async def runner(
    overwrite: bool,
    readonly: bool,
    allow_unfiltered: bool,
    select_joined: Tuple[str, ...],
    ignore_insert_column: Tuple[str, ...],
    ignore_select_column: Tuple[str, ...],
    ignore_update_column: Tuple[str, ...],
    ignore_select_joined_column: Tuple[str, ...],
    transport: TransportName,
    host: str,
    port: int,
) -> Optional[int]:
    """Generate the tools, verify the database, and run the server on ``transport``.

    Returns a process exit code on failure, or ``None`` on a clean shutdown. A
    pool that fails to close raises.
    """
    if transport == "stdio" and (host != "127.0.0.1" or port != 8000):
        raise click.BadParameter("Host and port should not be set when using 'stdio' transport.")

    failure = "The server did not start"
    try:
        await load_dynamic_tools(
            overwrite=overwrite,
            readonly=readonly,
            allow_unfiltered=allow_unfiltered,
            ignore_insert_columns=list(ignore_insert_column),
            ignore_select_columns=list(ignore_select_column),
            ignore_update_columns=list(ignore_update_column),
            ignore_select_joined_columns=list(ignore_select_joined_column),
            select_joined=[group.split(",") for group in select_joined or []],
        )

        # ping pg (fail fast on a bad connection before starting the server)
        async with get_async_connection():
            pass

        failure = "Server terminated with an unexpected error"
        await _serve(transport, **({} if transport == "stdio" else {"host": host, "port": port}))
    except Exception:
        logging.exception(failure)
        return 1
    finally:
        await close_connection_pool()
    return None


@click.command()
@click.option(
    "--overwrite/--no-overwrite",
    default=True,
    show_default=True,
    help="Regenerate the tool files on startup so they reflect the current schema. "
    "Use --no-overwrite to reuse the files an earlier start with the same version, database, role and flags wrote.",
)
@click.option(
    "--readonly",
    is_flag=True,
    help="Generate only read-only tools (e.g., select functions). No insert or update tools will be generated.",
)
@click.option(
    "--allow-unfiltered",
    is_flag=True,
    help="Allow update/delete tools to run without a WHERE filter (affects every row). "
    "Off by default: unfiltered updates and deletes raise an error.",
)
@click.option(
    "--select-joined",
    multiple=True,
    help="Tables to join in one select, each with its schema, "
    "e.g., --select-joined public.events,public.users,public.teams",
)
@click.option(
    "--ignore-insert-column",
    multiple=True,
    default=[],
    show_default="id, in tables where the database fills it",
    help="Columns to ignore when generating insert functions. Given, it replaces the default.",
)
@click.option(
    "--ignore-select-column",
    multiple=True,
    default=[],
    help="Columns to ignore when generating select functions.",
)
@click.option(
    "--ignore-update-column",
    multiple=True,
    default=["id"],
    show_default=True,
    help="Columns to ignore when generating update functions. Given, it replaces the default.",
)
@click.option(
    "--ignore-select-joined-column",
    multiple=True,
    default=[],
    help="Columns to ignore when generating select_joined functions.",
)
@click.option(
    "-t",
    "--transport",
    type=click.Choice(["stdio", "http", "sse", "streamable-http"]),
    default="stdio",
    show_default=True,
    help="Transport mechanism for the MCP server.",
)
@click.option(
    "--host",
    default="127.0.0.1",
    show_default=True,
    help="Host to bind the server to (used only with HTTP/SSE transports).",
)
@click.option(
    "--port",
    default=8000,
    show_default=True,
    type=int,
    help="Port number to bind the server to (used only with HTTP/SSE transports).",
)
def main(**options: Any) -> None:
    """Generate scoped PostgreSQL CRUD MCP tools from a live schema."""
    try:
        postgres_settings()
    except InvalidSettingsError as error:
        raise click.ClickException(str(error)) from error
    with asyncio.Runner() as loop:
        try:
            sys.exit(loop.run(_until_terminated(runner(**options))))
        # The pool is closed, or a second signal broke off the wait for that.
        # An orderly exit would wait for the read of stdin.
        except KeyboardInterrupt:
            os._exit(INTERRUPTED)
        except asyncio.CancelledError:
            os._exit(0)


if __name__ == "__main__":
    main()
