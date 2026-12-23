"""Cancellation during MCP initialization must not orphan its worker."""
import asyncio
import pytest
from tq_arena.tools import MCPPool


def test_cancel_pending_mcp_initialization_cleans_worker(monkeypatch):
    async def run():
        pool = MCPPool(); started = asyncio.Event(); closed = asyncio.Event(); workers = []
        async def worker(*args):
            workers.append(asyncio.current_task()); started.set()
            try: await asyncio.Event().wait()
            finally: closed.set()
        monkeypatch.setattr(pool, '_worker', worker)
        task = asyncio.create_task(pool.sync([{'id':'pending'}]))
        try:
            await started.wait(); task.cancel()
            with pytest.raises(asyncio.CancelledError): await task
            assert closed.is_set(), 'Pending MCP worker survived initialization cancellation'
        finally:
            for item in workers: item.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
    asyncio.run(run())


def test_a_server_that_failed_is_tried_again_only_when_asked_or_changed(monkeypatch):
    async def run():
        pool, tried = MCPPool(), []

        async def connect(server):
            tried.append(server['command'])
            raise ExceptionGroup('unhandled errors in a TaskGroup', [FileNotFoundError('no such program')])
        monkeypatch.setattr(pool, '_connect', connect)
        broken = {'id': 'x', 'command': 'one'}
        await pool.sync([broken])
        assert pool.status() == {'x': {'ok': False, 'error': 'FileNotFoundError: no such program'}}
        await pool.sync([broken, {'id': 'off', 'enabled': False}])
        assert tried == ['one'] and 'x' in pool.status()  # another change does not wait for it again
        await pool.restart('x', [broken])
        assert tried == ['one', 'one']
        await pool.sync([{**broken, 'command': 'two'}])
        assert tried == ['one', 'one', 'two']
        await pool.sync([])
        assert pool.status() == {} and pool.failed == {}
    asyncio.run(run())
