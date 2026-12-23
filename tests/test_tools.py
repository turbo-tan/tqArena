import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx

from test_store import ROOT, run_app_python


def test_actual_stdio_mcp_reconnect_error_and_disabled_lifecycle(tmp_path):
    fixture = str(ROOT / 'tests/mcp_fixture.py')
    result = run_app_python('''
import asyncio,json,sys
from tq_arena.tools import MCPPool
async def main():
 p=MCPPool(); cfg={'id':'fixture','transport':'stdio','command':sys.executable,'args':[''' + repr(fixture) + ''','--label','first']}
 await p.sync([cfg]); assert p.status()['fixture']['ok'],p.status()
 first=await p.call('fixture__echo',{'text':'hello'})
 error=await p.call('fixture__fail',{})
 cfg['args'][-1]='second'; await p.sync([cfg]); second=await p.call('fixture__echo',{'text':'hello'})
 await p.sync([{**cfg,'enabled':False}]); disabled=p.status(); await p.close_all()
 print(json.dumps(dict(first=first,second=second,error=error,disabled=disabled)))
asyncio.run(main())
''', tmp_path)
    assert result['first'] == 'first: hello'
    assert result['second'] == 'second: hello'
    assert 'Error executing tool fail' in result['error']
    assert 'error' in json.loads(result['error'])
    assert result['disabled'] == {}


def test_actual_http_mcp_lifecycle(tmp_path):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    python = os.environ.get('ARENA_TEST_PYTHON', str(ROOT / '.venv/bin/python'))
    if not Path(python).exists():
        python = sys.executable
    with (tmp_path / 'mcp.log').open('w') as log:
        proc = subprocess.Popen([python, str(ROOT / 'tests/mcp_fixture.py'), '--port', str(port)], stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                try:
                    httpx.get(f'http://127.0.0.1:{port}/mcp', timeout=.3)
                    break
                except httpx.HTTPError:
                    time.sleep(.05)
            result = run_app_python('''
import asyncio,json
from tq_arena.tools import MCPPool
async def main():
 p=MCPPool(); cfg={'id':'http-fixture','transport':'http','url':''' + repr(f'http://127.0.0.1:{port}/mcp') + ''','headers':{'X-Arena-Fixture':'first'}}; await p.sync([cfg]); status=p.status()
 if not status['http-fixture']['ok']: raise AssertionError(status)
 result=await p.call('http-fixture__echo',{'text':'HTTP'})
 old_task=p.sessions['http-fixture'][1]; cfg['headers']['X-Arena-Fixture']='second'; await p.sync([cfg])
 assert old_task.done() and p.sessions['http-fixture'][1] is not old_task
 again=await p.call('http-fixture__echo',{'text':'after reconnect'})
 await p.close_all(); print(json.dumps({'result':result,'again':again,'closed':p.status()}))
asyncio.run(main())
''', tmp_path)
            assert result == {'result': 'first: HTTP', 'again': 'first: after reconnect', 'closed': {}}
        finally:
            proc.terminate(); proc.wait(timeout=8)


def test_bundled_examples_start_and_describe_their_tools(arena):
    examples = arena.get('/api/tools/examples').json()['examples']
    text = next(item for item in examples if item['name'] == 'Text tools')
    config = arena.get('/api/config').json()
    config['mcp_servers'] = [{'id': 'text', 'transport': 'stdio', 'command': text['command'], 'args': text['args'], 'enabled': True}]
    assert arena.put('/api/config', config).status_code == 200
    state = arena.get('/api/tools').json()['mcp']['text']
    assert state['ok'] and state['tools'] == ['word_count'] and state['about']['word_count']


def test_models_see_names_without_hyphens_and_the_call_finds_the_tool():
    import asyncio
    from types import SimpleNamespace as Item
    import pytest
    from tq_arena.tools import MCPPool

    async def run():
        pool, asked = MCPPool(), []

        async def worker(queue):
            while item := await queue.get():
                asked.append(item[0])
                item[2].set_result('done')

        def server(*tools):
            queue = asyncio.Queue()
            return queue, asyncio.create_task(worker(queue)), [Item(name=name, description='', input_schema=None) for name in tools]
        pool.sessions = {'text-tools': server('word-count', 'plain'), 'a-b': server('x'), 'a_b': server('x')}
        names = [item['function']['name'] for item in pool.schemas({'text-tools'})]
        assert names == ['text_tools__word_count', 'text_tools__plain']
        assert await pool.call('text_tools__word_count', {}) == 'done'
        assert await pool.call('text-tools__word-count', {}) == 'done'  # a name from an older answer
        assert asked == ['word-count', 'word-count']
        assert await pool.call('a_b__x', {}) == 'done'
        for name in ('text_tools__other', 'gone__x'):
            with pytest.raises(ValueError):
                await pool.call(name, {})
        for queue, _, _ in pool.sessions.values():
            queue.put_nowait(None)
    asyncio.run(run())


def test_site_icons_come_only_with_duckduckgo_and_only_as_pictures(tmp_path):
    result = run_app_python('''
import asyncio, json, httpx
from tq_arena import tools
asked = []
def reply(request):
    asked.append(str(request.url))
    if 'gone' in str(request.url): return httpx.Response(404, content=b'\\x89PNG')
    if 'script' in str(request.url): return httpx.Response(200, content=b'<svg onload=x>')
    return httpx.Response(200, content=b'\\x89PNG icon')
real = httpx.AsyncClient
httpx.AsyncClient = lambda **kw: real(transport=httpx.MockTransport(reply), **kw)
async def main():
    first = await tools.site_icon('tqllm.com')
    assert first == (b'\\x89PNG icon', 'image/png') and await tools.site_icon('tqllm.com') == first and len(asked) == 1
    assert await tools.site_icon('gone.example') is None and await tools.site_icon('script.example') is None
    count = len(asked)
    for host in ('localhost', '127.0.0.1', 'a.b/../c.com', 'x.com?q=1', 'UPPER.com', '-' * 300 + '.com'):
        assert await tools.site_icon(host) is None, host
    for provider in ('searxng', 'tavily', 'mock'):
        assert await tools.site_icon('other.example', {'provider': provider}) is None
    assert len(asked) == count
    print(json.dumps('ok'))
asyncio.run(main())
''', tmp_path)
    assert 'ok' in str(getattr(result, 'stdout', result))
