"""Unit tests for the connection module: the pool, built once and closed when the
database work in flight has ended; a read's autocommit and its reset; the doors
run_read and run_write, a cancelled call among it; and what an error does in the
pool's opening, in the work and in the reset. psycopg's pool and connections are
stubbed throughout.
"""

import asyncio
import logging
from functools import partial

import pytest
from anyio import CancelScope


class _FakeCur:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeConn:
    def __init__(self):
        self.closed = False
        self.autocommit_calls = []
        self.left_with = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, *exc):
        self.left_with.append(exc_type)
        return False

    async def set_autocommit(self, value):
        self.autocommit_calls.append(value)

    def cursor(self, *args, **kwargs):
        return _FakeCur()


class _FakePool:
    def __init__(self, conninfo, **kwargs):
        self.conninfo = conninfo
        self.kwargs = kwargs
        self.opened = False
        self.closed = False
        self.conn = _FakeConn()
        self.returned = None

    async def open(self):
        self.opened = True

    async def close(self):
        self.closed = True

    async def getconn(self):
        return self.conn

    async def putconn(self, conn):
        self.returned = conn

    def connection(self):
        return self.conn


@pytest.fixture
def fake_pool(monkeypatch):
    import tai42_mcp_dynamic_postgres.database.connection as conn_mod

    monkeypatch.setattr(conn_mod, "AsyncConnectionPool", _FakePool)
    monkeypatch.setattr(conn_mod, "_pool", None)
    yield conn_mod
    conn_mod._pool = None


def test_build_conninfo_includes_statement_timeout():
    from tai42_mcp_dynamic_postgres.database.connection import _build_conninfo

    info = _build_conninfo()
    assert "dbname=" in info
    assert "statement_timeout=30000" in info
    assert "datestyle=ISO" in info
    # The secret password value is included in the conninfo but never logged.
    assert "test_password" in info


async def test_pool_is_a_singleton_and_opened(fake_pool):
    p1 = await fake_pool.get_connection_pool()
    p2 = await fake_pool.get_connection_pool()
    assert p1 is p2
    assert p1.opened is True


async def test_close_only_closes_a_created_pool(fake_pool, monkeypatch):
    built = []

    def build(*args, **kwargs):
        built.append(_FakePool(*args, **kwargs))
        return built[-1]

    monkeypatch.setattr(fake_pool, "AsyncConnectionPool", build)
    # No pool built yet: closing is a no-op (does not build one just to close).
    await fake_pool.close_connection_pool()
    assert built == []

    pool = await fake_pool.get_connection_pool()
    await fake_pool.close_connection_pool()
    assert built == [pool]
    assert pool.closed is True
    assert fake_pool._pool is None


async def test_get_async_connection_returns_conn_to_pool(fake_pool):
    async with fake_pool.get_async_connection() as conn:
        assert conn is not None
    pool = await fake_pool.get_connection_pool()
    assert pool.returned is pool.conn


async def test_read_path_runs_autocommit_and_resets_before_return(fake_pool):
    # The read path runs in autocommit so a SELECT leaves the connection IDLE
    # (no pool reset WARNING / rollback round-trip), then resets to the pool
    # default before returning so a later write checkout stays transactional.
    async with fake_pool.get_async_connection() as conn:
        assert conn.autocommit_calls == [True]
    assert conn.autocommit_calls == [True, False]


class _ResetBoomConn(_FakeConn):
    # A connection that died mid-statement: resetting autocommit before return
    # raises (psycopg's real _check_intrans_gen requires an IDLE connection).
    async def set_autocommit(self, value):
        self.autocommit_calls.append(value)
        if value is False:
            raise RuntimeError("reset failed: connection not IDLE")


class _ResetBoomPool(_FakePool):
    def __init__(self, conninfo, **kwargs):
        super().__init__(conninfo, **kwargs)
        self.conn = _ResetBoomConn()


async def test_putconn_runs_even_when_autocommit_reset_fails(fake_pool, caplog):
    # A failed autocommit reset must not skip putconn, or the pool slot leaks; the
    # pool's own reset discards the broken connection on return.
    fake_pool.AsyncConnectionPool = _ResetBoomPool
    with caplog.at_level(logging.ERROR):
        async with fake_pool.get_async_connection() as conn:
            assert conn is not None
    pool = await fake_pool.get_connection_pool()
    assert pool.returned is pool.conn
    # The reset failure is surfaced loudly (logged with traceback), not swallowed.
    reset_errors = [r for r in caplog.records if r.levelno == logging.ERROR and "reset autocommit" in r.message.lower()]
    assert reset_errors
    assert reset_errors[0].exc_info is not None


async def test_original_read_error_not_masked_by_failed_reset(fake_pool):
    # When an original read error is in flight AND the autocommit reset also
    # fails, the original read error must propagate (the reset error must not
    # mask it), and the connection is still returned to the pool.
    fake_pool.AsyncConnectionPool = _ResetBoomPool
    with pytest.raises(ValueError, match="original read boom"):
        async with fake_pool.get_async_connection():
            raise ValueError("original read boom")
    pool = await fake_pool.get_connection_pool()
    assert pool.returned is pool.conn


async def test_pool_open_failure_closes_partial_pool(fake_pool):
    created = []

    class _FailOpenPool(_FakePool):
        def __init__(self, conninfo, **kwargs):
            super().__init__(conninfo, **kwargs)
            created.append(self)

        async def open(self):
            raise RuntimeError("open failed")

    fake_pool.AsyncConnectionPool = _FailOpenPool
    with pytest.raises(RuntimeError, match="open failed"):
        await fake_pool.get_connection_pool()
    # The partially-constructed pool is closed (workers not orphaned) and no
    # half-open pool is cached.
    assert created
    assert created[0].closed is True
    assert fake_pool._pool is None


async def test_cursor_yields_cursor(fake_pool):
    async with fake_pool.cursor() as cur:
        assert cur is not None


DOORS = pytest.mark.parametrize("door", ["run_read", "run_write"])


@DOORS
async def test_a_door_hands_the_work_a_cursor_and_gives_its_result(fake_pool, door):
    async def work(cur):
        assert isinstance(cur, _FakeCur)
        return 7

    assert await getattr(fake_pool, door)(work) == 7


async def test_a_read_runs_in_autocommit_and_a_write_in_the_transaction_of_its_connection(fake_pool):
    async def work(_cur):
        return None

    conn = (await fake_pool.get_connection_pool()).conn
    await fake_pool.run_write(work)
    assert (conn.autocommit_calls, conn.left_with) == ([], [None])
    await fake_pool.run_read(work)
    assert (conn.autocommit_calls, conn.left_with) == ([True, False], [None])


@DOORS
async def test_a_failure_of_the_work_reaches_the_caller(fake_pool, caplog, door):
    async def work(_cur):
        raise ValueError("work failed")

    with pytest.raises(ValueError, match="work failed"):
        await getattr(fake_pool, door)(work)
    assert caplog.records == []


async def cancelled_at_its_wait(door, work):
    """Run ``work`` through ``door`` and cancel its scope, as the server does; return whether the cancel came out.

    ``work`` sets its first event as it begins to wait for the second, which is set once the call has left: work that
    was not cancelled ends there.
    """
    waits, left = asyncio.Event(), asyncio.Event()
    with CancelScope() as scope:
        running = asyncio.ensure_future(waits.wait())
        running.add_done_callback(lambda _: scope.cancel())
        await door(lambda _cur: work(waits, left))
    left.set()
    return scope.cancelled_caught


async def ends_in_three_steps(waits, left, steps):
    """Wait until cancelled, then wait three times more, as psycopg's cancel of a statement does; note each in steps."""
    waits.set()
    try:
        await left.wait()
    except asyncio.CancelledError:
        for step in range(3):
            await asyncio.sleep(0.001)
            steps.append(step)
        raise


@DOORS
async def test_a_cancelled_call_leaves_at_once_and_the_pool_closes_after_its_work_has_ended(fake_pool, caplog, door):
    order = []

    async def close():
        order.append("closed")

    (await fake_pool.get_connection_pool()).close = close
    work = partial(ends_in_three_steps, steps=order)
    assert await cancelled_at_its_wait(getattr(fake_pool, door), work)
    assert order == []
    await fake_pool.close_connection_pool()
    assert order == [0, 1, 2, "closed"]
    assert caplog.records == []


async def test_what_the_work_of_a_cancelled_call_fails_with_is_logged(fake_pool, caplog):
    async def work(waits, left):
        waits.set()
        try:
            await left.wait()
        except asyncio.CancelledError:
            raise ValueError("failed after the cancel") from None

    assert await cancelled_at_its_wait(fake_pool.run_write, work)
    await fake_pool.close_connection_pool()
    assert "The database work of a cancelled call failed" in caplog.text
    assert "failed after the cancel" in caplog.text


async def test_a_call_that_has_yet_to_take_the_pool_ends_before_the_pool_closes(fake_pool):
    async def work(_cur):
        return fake_pool._pool.closed

    call = asyncio.ensure_future(fake_pool.run_read(work))
    # The call has begun its work, which waits for its first turn.
    await asyncio.sleep(0)
    assert fake_pool._pool is None
    async with asyncio.timeout(5):
        await fake_pool.close_connection_pool()
    assert await call is False
    assert fake_pool._pool is None


async def test_a_cancelled_close_ends_at_once_and_leaves_the_work_running(fake_pool):
    running, released = asyncio.Event(), asyncio.Event()

    async def work(_cur):
        running.set()
        await released.wait()

    call = asyncio.ensure_future(fake_pool.run_read(work))
    await running.wait()
    closing = asyncio.ensure_future(fake_pool.close_connection_pool())
    await asyncio.sleep(0.01)
    closing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await closing
    assert not call.done()
    assert fake_pool._pool.closed is False
    released.set()
    await call
