"""Process-wide async connection pool and cursor helpers."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from typing import Any, Optional

from psycopg import AsyncConnection, AsyncCursor
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool

from tai42_mcp_dynamic_postgres.config.settings import postgres_settings
from tai42_mcp_dynamic_postgres.database.type_adapters import register_types_loaders

logger = logging.getLogger(__name__)

# The single process-wide pool. Built lazily on first use and closed once on
# shutdown; never rebuilt merely to be closed.
_pool: Optional[AsyncConnectionPool[AsyncConnection[Any]]] = None
_pool_lock = asyncio.Lock()
# The database work of the calls in flight; the pool closes after the last of it has ended.
_running: set[asyncio.Task[Any]] = set()


# How a session writes and reads values is not left to the role or the database, whose own settings may differ:
# psycopg reads a timestamptz in the ISO style alone, a float keeps its value only with the extra digits, a null in an
# array is otherwise the text NULL, and text comes as bytes, or not at all, in another encoding.
_SESSION_SETTINGS = {"datestyle": "ISO", "extra_float_digits": "3", "array_nulls": "on", "client_encoding": "UTF8"}


def _build_conninfo() -> str:
    """Assemble the libpq conninfo string from settings.

    ``make_conninfo`` escapes each value so passwords or names with special
    characters cannot break out. Built lazily and never stored at module scope, so
    the cleartext password is not a global.
    """
    settings = postgres_settings()
    # Cap any single statement so a runaway query cannot hold a pool slot.
    session = {"statement_timeout": settings.statement_timeout, **_SESSION_SETTINGS}
    return make_conninfo(
        host=settings.host,
        port=settings.port,
        dbname=settings.db,
        user=settings.user,
        password=settings.password.get_secret_value(),
        options=" ".join(f"-c {name}={value}" for name, value in session.items()),
    )


async def get_connection_pool() -> AsyncConnectionPool[AsyncConnection[Any]]:
    """Return the process-wide pool, opening it on first use.

    A partial pool that fails to open is closed before the error propagates, so
    no background workers are orphaned.
    """
    global _pool
    async with _pool_lock:
        if _pool is None:
            settings = postgres_settings()
            pool: AsyncConnectionPool[AsyncConnection[Any]] = AsyncConnectionPool(
                conninfo=_build_conninfo(),
                min_size=settings.pool_min_size,
                max_size=settings.pool_max_size,
                timeout=settings.pool_timeout,
                max_lifetime=settings.pool_max_lifetime,
                # Register type loaders once per physical connection, not per checkout.
                configure=register_types_loaders,
                open=False,
            )
            try:
                await pool.open()
            except BaseException:
                # Opening spun up background workers; close the partial pool so
                # they are not orphaned, then propagate (``_pool`` stays None).
                await pool.close()
                raise
            _pool = pool
        return _pool


async def close_connection_pool() -> None:
    """Close the pool, if one was opened, once the database work of every call in flight has ended.

    A signal that ends the server cancels each call, whose work then cancels its statement in the database and returns
    its connection; a database that does not answer the cancel holds the close until it does or until the wait is
    cancelled. A client that closes its input cancels no call: the statements run to their end. The wait stands
    before the lock, which a call's work takes to get the pool.
    """
    global _pool
    if _running:
        await asyncio.wait(_running)
    async with _pool_lock:
        if _pool is not None:
            await _pool.close()
            _pool = None


@asynccontextmanager
async def get_async_connection() -> AsyncGenerator[AsyncConnection[Any], None]:
    """Async context manager yielding a pooled DB connection in autocommit mode.

    The read/introspection path: autocommit leaves a SELECT-only connection IDLE,
    so returning it triggers no reset warning or rollback. Autocommit is reset to
    the pool default before return, or a later write checkout of the same physical
    connection would inherit it and lose its transactional guarantee.
    """
    pool: Optional[AsyncConnectionPool[AsyncConnection[Any]]] = None
    conn: Optional[AsyncConnection[Any]] = None

    try:
        pool = await get_connection_pool()
        conn = await pool.getconn()
        await conn.set_autocommit(True)
        yield conn
    finally:
        if conn is not None and pool is not None:
            # Reset autocommit to the pool default so a later write checkout stays
            # transactional. A connection that died mid-statement raises here; log
            # but fall through to putconn (which discards a broken connection) and
            # never let this mask the original read error.
            try:
                await conn.set_autocommit(False)
            except Exception:
                logger.exception("Failed to reset autocommit before returning connection to the pool")
            await pool.putconn(conn)


@asynccontextmanager
async def cursor() -> AsyncGenerator[AsyncCursor[Any], None]:
    """Async context manager yielding a cursor over a pooled connection."""
    async with get_async_connection() as conn, conn.cursor() as cur:
        yield cur


def _log_failure(task: asyncio.Task[Any]) -> None:
    """Log what the database work of a cancelled call failed with: its call was answered before the work ended."""
    if not task.cancelled() and (error := task.exception()) is not None:
        logger.error("The database work of a cancelled call failed", exc_info=error)


async def _in_own_task[T](work: Coroutine[Any, Any, T]) -> T:
    """Await ``work`` in a task of its own; a cancelled call cancels it once and leaves it to end in its own time.

    At one cancel psycopg cancels the statement in the database, rolls back and returns the connection. The server's
    cancel scope cancels every await of the call's own task until the call is left, and with them each of those steps.
    The pool's close alone waits for the work: over HTTP the server's shutdown waits for its calls where no signal
    reaches it. The call is answered as cancelled before this runs, so what the work then fails with goes to the log
    alone: a second answer ends the server.
    """
    task = asyncio.create_task(work)
    _running.add(task)
    task.add_done_callback(_running.discard)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        task.cancel()
        task.add_done_callback(_log_failure)
        raise


async def run_read[T](work: Callable[[AsyncCursor[Any]], Awaitable[T]]) -> T:
    """Run the reading ``work`` of a tool call on a cursor in autocommit mode; a cancelled call ends its statement."""

    async def read() -> T:
        async with cursor() as cur:
            return await work(cur)

    return await _in_own_task(read())


async def run_write[T](work: Callable[[AsyncCursor[Any]], Awaitable[T]]) -> T:
    """Run the writing ``work`` of a tool call on a cursor; a cancelled call ends its statement.

    It commits on success and rolls back on an exception.
    """

    async def write() -> T:
        pool = await get_connection_pool()
        async with pool.connection() as conn, conn.cursor() as cur:
            return await work(cur)

    return await _in_own_task(write())
