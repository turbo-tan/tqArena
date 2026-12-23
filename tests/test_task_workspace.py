import asyncio
import json
import os

import pytest

from tq_arena import task_workspace


def test_container_runtime_unavailable(tmp_path, monkeypatch):
    monkeypatch.delenv('TQ_ARENA_CODE_IMAGE', raising=False)
    with pytest.raises(ValueError, match='require Docker'):
        asyncio.run(task_workspace.run(tmp_path, 'a' * 32, 'workspace_shell', {'code': 'exit 0'}))
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(os.getenv('TQ_ARENA_CONTAINER_GATE') != '1', reason='requires a trusted local Docker image')
def test_workspace_edit_and_test_with_host_untouched(tmp_path):
    task_id = 'a' * 32
    sentinel = tmp_path / 'host.txt'
    sentinel.write_text('untouched')

    async def run(tool, **args):
        return json.loads(await task_workspace.run(tmp_path, task_id, tool, args))

    async def gate():
        assert (await run('workspace_write', path='demo/calc.py', content='def total(): return 42\n'))['exit_code'] == 0
        assert (await run('workspace_write', path='demo/check.py', content='from calc import total\nassert total() == 42\nprint("passed")\n'))['exit_code'] == 0
        result = await run('workspace_shell', code='python3 demo/check.py')
        assert result == {'exit_code': 0, 'output': 'passed\n'}
        assert 'return 42' in (await run('workspace_read', path='demo/calc.py'))['output']
        assert (await run('workspace_write', path='../host.txt', content='changed'))['exit_code'] != 0
        result = await run('workspace_python', code='import socket\nassert set(n for _, n in socket.if_nameindex()) == {"lo"}\n')
        assert result['exit_code'] == 0, result

    asyncio.run(gate())
    assert sentinel.read_text() == 'untouched'


@pytest.mark.skipif(os.getenv('TQ_ARENA_CONTAINER_GATE') != '1', reason='requires a trusted local Docker image')
def test_worker_stop_cleans_up_running_container(tmp_path):
    task_id = 'b' * 32

    async def check():
        job = asyncio.create_task(task_workspace.run(tmp_path, task_id, 'workspace_shell', {
            'code': 'printf ready > ready\nsleep 60\nprintf failed > survived\n',
        }))
        workspace = tmp_path / 'task-workspaces' / task_id
        try:
            async with asyncio.timeout(8):
                while not (workspace / 'ready').exists():
                    if job.done():
                        pytest.fail(await job)
                    await asyncio.sleep(.05)
        finally:
            if not job.done():
                job.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await job
        assert not (workspace / 'survived').exists()
        query = await asyncio.create_subprocess_exec(
            'docker', 'ps', '--no-trunc', '--filter', 'name=tqa-task-', '--format', '{{.Mounts}}',
            stdout=asyncio.subprocess.PIPE,
        )
        mounts, _ = await query.communicate()
        assert str(workspace).encode() not in mounts

    asyncio.run(check())
