"""The connection pool in front of a real PostgreSQL: how a call waits for its connection."""

import asyncio

import pytest

from tai42_mcp_dynamic_postgres.database.connection import close_connection_pool, get_connection_pool, run_read

pytestmark = pytest.mark.integration


async def begun_beside_a_cancel(turns):
    """Let the holder of the one connection go, and ``turns`` turns of the loop later cancel the call waiting for it.

    Return whether the call's work began before its cancel, and whether it began after it.
    """
    held, free, begun = asyncio.Event(), asyncio.Event(), []

    async def hold(_cur):
        held.set()
        await free.wait()

    async def work(_cur):
        running = asyncio.current_task()
        assert running is not None
        begun.append(bool(running.cancelling()))

    holder = asyncio.create_task(run_read(hold))
    await held.wait()
    call = asyncio.create_task(run_read(work))
    pool = await get_connection_pool()
    while not pool.get_stats()["requests_waiting"]:
        await asyncio.sleep(0)
    free.set()
    for _ in range(turns):
        await asyncio.sleep(0)
    call.cancel()
    await asyncio.wait([holder, call])
    await close_connection_pool()
    return False in begun, True in begun


@pytest.mark.usefixtures("db")
async def test_a_call_cancelled_as_a_connection_comes_free_does_not_begin_its_work(set_settings):
    set_settings(PG_POOL_MIN_SIZE="1", PG_POOL_MAX_SIZE="1")
    await close_connection_pool()
    before, after = zip(*[await begun_beside_a_cancel(turns) for turns in range(30)], strict=True)
    assert not any(after)
    # The cancels lie on both sides of the moment the call is handed the connection.
    assert not before[0]
    assert before[-1]
