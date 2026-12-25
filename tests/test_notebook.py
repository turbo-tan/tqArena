"""Notebook: store CRUD, kernel execution (DataFrame HTML, matplotlib PNG, errors, interrupt, idle stop),
ipynb round trip, owner-only routes and the per-cell ask flow against the mock engine."""
import asyncio
import json
import time

import httpx
import pytest

from tq_arena import notebook as nbm
from tq_arena.store import DuckDBStore


# Store

def test_notebook_store_crud(tmp_path):
    store = DuckDBStore(tmp_path / 'arena.duckdb')
    try:
        nid = store.create_notebook('First', None, [{'kind': 'markdown', 'source': '# t'}, {'kind': 'code', 'source': 'a = 1'}])
        nb = store.notebook(nid)
        assert [c['kind'] for c in nb['cells']] == ['markdown', 'code'] and nb['cells'][1]['source'] == 'a = 1'
        first, second = (c['id'] for c in nb['cells'])
        third = store.add_notebook_cell(nid, {'kind': 'code', 'source': 'b = 2'}, 1)
        assert [c['id'] for c in store.notebook_cells(nid)] == [first, third, second]
        assert store.move_notebook_cell(nid, first, 5)
        assert [c['id'] for c in store.notebook_cells(nid)] == [third, second, first]
        outputs = [{'output_type': 'stream', 'name': 'stdout', 'text': 'hi\n'}]
        chat = [{'role': 'user', 'content': 'make a chart'}]
        store.update_notebook_cell(nid, second, source='a = 3', outputs=outputs, chat=chat, execution_count=4, status='ok')
        cell = store.notebook_cell(nid, second)
        assert (cell['source'], cell['outputs'], cell['chat'], cell['execution_count'], cell['status']) == ('a = 3', outputs, chat, 4, 'ok')
        store.update_notebook(nid, name='Renamed', engine_id='local')
        assert store.notebooks()[0] | {} and store.notebooks()[0]['name'] == 'Renamed' and store.notebooks()[0]['cells'] == 3
        assert store.delete_notebook_cell(nid, third) and [c['position'] for c in store.notebook_cells(nid)] == [0, 1]
        assert not store.delete_notebook_cell(nid, third)
        assert store.delete_notebook(nid) and store.notebook(nid) is None and store.notebook_cells(nid) == []
    finally:
        store.close()


# Kernel (in process, no HTTP)

def run(coro):
    return asyncio.run(coro)


def test_kernel_dataframe_html_plot_png_variables_and_errors(tmp_path):
    async def scenario():
        kernels = nbm.Kernels(tmp_path / 'nb')
        kernel = kernels.get('n1')
        try:
            r = await kernel.execute("import pandas as pd; df = pd.DataFrame({'a':[1,2]}); df")
            assert r['status'] == 'ok', r
            result = next(o for o in r['outputs'] if o['output_type'] == 'execute_result')
            assert '<table' in result['data']['text/html'] and 'text/plain' in result['data']
            df = next(v for v in kernel.variables if v['name'] == 'df')
            assert df['type'] == 'DataFrame' and 'shape (2, 1)' in df['info']
            r = await kernel.execute("import matplotlib.pyplot as plt\nplt.plot([1, 2, 3])\nplt.show()")
            assert r['status'] == 'ok', r
            image = next(o for o in r['outputs'] if o['output_type'] == 'display_data')
            assert image['data']['image/png'].startswith('iVBOR')
            r = await kernel.execute("import sys, os; print(sys.executable); print(os.getcwd())")
            import sys
            assert r['outputs'][0]['text'].split('\n')[:2] == [sys.executable, str(tmp_path / 'nb' / 'n1')]
            r = await kernel.execute("1/0")
            err = r['outputs'][-1]
            assert r['status'] == 'error' and err['ename'] == 'ZeroDivisionError' and err['traceback']
            assert not any('\x1b[' in line for line in err['traceback'])
            assert kernels.state('n1')['state'] == 'idle'
        finally:
            await kernels.close()
        assert kernels.state('n1')['state'] == 'stopped' and kernel.km is None
    run(scenario())


def test_kernel_interrupt_and_idle_shutdown(tmp_path):
    async def scenario():
        kernels = nbm.Kernels(tmp_path / 'nb', idle_seconds=60)
        kernel = kernels.get('n2')
        try:
            await kernel.execute('x = 41')
            task = asyncio.create_task(kernel.execute('import time\ntime.sleep(60)'))
            await asyncio.sleep(1.5)
            assert kernels.state('n2')['state'] == 'busy'
            await kernel.interrupt()
            r = await asyncio.wait_for(task, 20)
            assert r['status'] == 'error' and r['outputs'][-1]['ename'] == 'KeyboardInterrupt'
            r = await kernel.execute('x + 1')
            assert r['outputs'][0]['data']['text/plain'] == '42'  # same kernel, state kept
            await kernels.reap()
            assert kernel.alive  # used just now
            await kernels.reap(now=time.monotonic() + 120)
            assert not kernel.alive and kernels.state('n2')['state'] == 'stopped'
        finally:
            await kernels.close()
    run(scenario())


def test_kernel_stopped_during_a_run_reports_an_error(tmp_path):
    async def scenario():
        kernels = nbm.Kernels(tmp_path / 'nb')
        kernel = kernels.get('n3')
        try:
            task = asyncio.create_task(kernel.execute('import time\ntime.sleep(60)'))
            for _ in range(100):
                await asyncio.sleep(.1)
                if kernel.busy and kernel.alive:
                    break
            await asyncio.sleep(.5)
            await kernels.stop('n3')
            r = await asyncio.wait_for(task, 20)
            assert r['status'] == 'error' and r['outputs'][-1]['ename'] == 'KernelStopped', r
            assert kernels.state('n3')['state'] == 'stopped'
            again = await kernels.get('n3').execute('6 * 7')  # a new kernel starts on the next run
            assert again['outputs'][0]['data']['text/plain'] == '42'
        finally:
            await kernels.close()
    run(scenario())


def test_output_caps_and_summaries():
    big = nbm.clean_output({'output_type': 'stream', 'name': 'stdout', 'text': 'x' * (nbm.TEXT_CAP + 10)})
    assert big['text'].endswith('[... output trimmed]')
    image = nbm.clean_output({'output_type': 'display_data', 'data': {'image/png': 'A' * (nbm.IMAGE_CAP + 1)}})
    assert image['data'] == {'text/plain': '[image too large to keep]'}
    assert nbm.clean_output({'output_type': 'display_data', 'data': {'application/x-unknown': 'x'}}) is None
    summary = nbm.summarise_outputs([{'output_type': 'execute_result', 'data': {'text/plain': '   a\n0  1', 'text/html': '<table>'}},
                                     {'output_type': 'display_data', 'data': {'image/png': 'iVBOR'}},
                                     {'output_type': 'error', 'ename': 'KeyError', 'evalue': "'b'", 'traceback': []}])
    assert '<table>' not in summary and '[chart image]' in summary and "ERROR KeyError: 'b'" in summary
    assert nbm.extract_code('Sure:\n```python\ndf.head()\n```\nDone.') == 'df.head()\n'
    assert nbm.extract_code('no code here') is None
    assert nbm.is_loopback('127.0.0.1:7860') and nbm.is_loopback('[::1]:80') and nbm.is_loopback('localhost')
    assert not nbm.is_loopback('192.0.2.10:7860') and not nbm.is_loopback('evil.example')


def test_ipynb_round_trip_keeps_chat_and_validates():
    import nbformat
    nb = {'name': 'Round trip', 'engine_id': 'chat', 'cells': [
        {'id': 'a' * 32, 'kind': 'markdown', 'source': '# Title', 'outputs': [], 'execution_count': None, 'chat': []},
        {'id': 'b' * 32, 'kind': 'code', 'source': 'df', 'execution_count': 3,
         'outputs': [{'output_type': 'execute_result', 'execution_count': 3, 'data': {'text/plain': 'x', 'text/html': '<table></table>'}, 'metadata': {}},
                     {'output_type': 'stream', 'name': 'stdout', 'text': 'hi\n'},
                     {'output_type': 'error', 'ename': 'E', 'evalue': 'v', 'traceback': ['t']}],
         'chat': [{'role': 'user', 'content': 'show df', 'mode': 'ask'}, {'role': 'assistant', 'content': '```python\ndf\n```', 'code': 'df\n'}]}]}
    data = nbm.to_ipynb(nb)
    nbformat.validate(nbformat.from_dict(json.loads(json.dumps(data))))
    back = nbm.from_ipynb(json.loads(json.dumps(data)))
    assert back['name'] == 'Round trip' and back['engine_id'] == 'chat'
    assert [(c['kind'], c['source']) for c in back['cells']] == [('markdown', '# Title'), ('code', 'df')]
    assert back['cells'][1]['outputs'] == nb['cells'][1]['outputs'] and back['cells'][1]['chat'] == nb['cells'][1]['chat']
    with pytest.raises(ValueError):
        nbm.from_ipynb({'nbformat': 3, 'worksheets': []})


# HTTP routes against the running Arena

MOCK_CHAT = {'id': 'chat', 'name': 'Mock chat', 'kind': 'test', 'base_url': 'mock', 'model': 'mock-tqllm'}
HOSTED = {'id': 'hosted', 'name': 'Hosted', 'kind': 'openai-api', 'base_url': 'https://api.openai.com/v1', 'model': 'gpt'}


def add_engines(client, *extra):
    config = client.get('/api/config').json()
    config['engines'] = [e for e in config['engines'] if e['id'] == 'fixture'] + list(extra)
    assert client.put('/api/config', json=config).status_code == 200


def test_notebook_routes_seed_run_ask_apply_export_import(arena):
    with httpx.Client(base_url=arena.url, timeout=120) as c:
        add_engines(c, MOCK_CHAT, HOSTED)
        assert c.get('/notebook').status_code == 200
        listing = c.get('/api/notebooks').json()
        assert [n['name'] for n in listing['notebooks']] == ['Demo: sales by region']
        assert {e['id'] for e in listing['engines']} == {'fixture', 'chat'}  # the hosted engine is not offered
        demo = c.get('/api/notebooks/' + listing['notebooks'][0]['id']).json()
        ran = [c.post(f"/api/notebooks/{demo['id']}/cells/{cell['id']}/run").json()['cell'] for cell in demo['cells'] if cell['kind'] == 'code']
        assert [r['status'] for r in ran] == ['ok', 'ok', 'ok'], ran
        assert any('image/png' in o.get('data', {}) for o in ran[2]['outputs'])
        assert c.delete('/api/notebooks/' + demo['id']).status_code == 200
        assert c.get('/api/notebooks').json()['notebooks'] == []  # seeded once only

        nb = c.post('/api/notebooks', json={'name': 'Analysis'}).json()
        nid, first = nb['id'], nb['cells'][0]['id']
        r = c.post(f'/api/notebooks/{nid}/cells/{first}/run', json={'source': "import pandas as pd; df = pd.DataFrame({'a':[1,2]}); df"})
        cell = r.json()['cell']
        assert cell['status'] == 'ok' and '<table' in cell['outputs'][0]['data']['text/html']
        assert any(v['name'] == 'df' and v['type'] == 'DataFrame' for v in r.json()['kernel']['variables'])
        second = c.post(f'/api/notebooks/{nid}/cells', json={'kind': 'code'}).json()['id']

        assert c.post(f'/api/notebooks/{nid}/cells/{second}/ask', json={'text': 'summary', 'engine_id': 'hosted'}).status_code == 400
        assert c.post(f'/api/notebooks/{nid}/cells/{second}/ask', json={'text': ''}).status_code == 422
        asked = c.post(f'/api/notebooks/{nid}/cells/{second}/ask', json={'text': 'summary statistics of the table', 'engine_id': 'chat'})
        assert asked.status_code == 200, asked.text
        proposal = asked.json()
        assert proposal['code'] == 'df.describe()\n' and proposal['current'] == ''
        assert [m['role'] for m in proposal['chat']] == ['user', 'assistant'] and proposal['chat'][1]['code'] == 'df.describe()\n'
        # nothing runs until the user accepts: the cell is unchanged, then accept = save + run
        assert c.get(f'/api/notebooks/{nid}').json()['cells'][1]['source'] == ''
        applied = c.post(f'/api/notebooks/{nid}/cells/{second}/run', json={'source': proposal['code']}).json()['cell']
        assert applied['source'] == 'df.describe()\n' and applied['status'] == 'ok' and '<table' in applied['outputs'][0]['data']['text/html']
        assert len(applied['chat']) == 2

        bad = c.post(f'/api/notebooks/{nid}/cells', json={'kind': 'code', 'source': 'df["missing"]'}).json()['id']
        assert c.post(f'/api/notebooks/{nid}/cells/{bad}/run').json()['cell']['status'] == 'error'
        fix = c.post(f'/api/notebooks/{nid}/cells/{bad}/ask', json={'mode': 'fix', 'engine_id': 'chat'}).json()
        assert fix['code'] and fix['chat'][0]['content'] == 'Fix the error'
        explain = c.post(f'/api/notebooks/{nid}/cells/{bad}/ask', json={'mode': 'explain', 'engine_id': 'chat'}).json()
        assert explain['code'] is None and explain['reply']
        assert 'code' not in explain['chat'][-1]

        assert c.patch(f'/api/notebooks/{nid}', json={'name': 'Renamed', 'engine_id': 'chat'}).json()['name'] == 'Renamed'
        assert c.patch(f'/api/notebooks/{nid}', json={'engine_id': 'hosted'}).status_code == 400
        exported = c.get(f'/api/notebooks/{nid}/export')
        assert 'attachment' in exported.headers['content-disposition']
        data = exported.json()
        assert data['nbformat'] == 4 and data['cells'][1]['metadata']['tqarena']['chat'][1]['code'] == 'df.describe()\n'
        imported = c.post('/api/notebooks/import', json={'notebook': data, 'name': 'Copy'}).json()
        assert imported['name'] == 'Copy' and imported['engine_id'] == 'chat'
        assert [x['source'] for x in imported['cells']] == [x['source'] for x in c.get(f'/api/notebooks/{nid}').json()['cells']]
        assert imported['cells'][1]['chat'] == data['cells'][1]['metadata']['tqarena']['chat']
        assert c.post('/api/notebooks/import', json={'nbformat': 3}).status_code == 422

        state = c.post(f'/api/notebooks/{nid}/kernel/restart').json()
        assert state['state'] == 'idle' and state['variables'] == []
        assert c.post(f'/api/notebooks/{nid}/kernel/shutdown').json()['state'] == 'stopped'
        # a request that names another host (DNS rebinding, LAN without login) is refused in development mode
        assert c.get('/api/notebooks', headers={'Host': 'evil.example'}).status_code == 403


def test_notebook_default_is_the_connection_with_a_chosen_model():
    """A fresh install lists the built-in addresses first; the model the owner connected must still be the default."""
    built_in = {'id': 'built-in', 'name': 'tqserve', 'kind': 'tqllm', 'base_url': 'http://127.0.0.1:8090/v1', 'model': ''}
    mine = {'id': 'mine', 'name': 'Mine', 'kind': 'tqllm', 'base_url': 'http://127.0.0.1:8086/v1', 'model': 'tqllm'}

    class Server:
        def load_config(self):
            return {'engines': [built_in, mine]}

        def _engine(self, eid):
            return next(e for e in (built_in, mine) if e['id'] == eid)

    service = object.__new__(nbm.Notebooks)
    service.s = Server()
    assert [e['id'] for e in service.engines()] == ['mine', 'built-in']
    assert service.engine({'engine_id': None})['id'] == 'mine'
    assert service.engine({'engine_id': 'built-in'})['id'] == 'built-in'


def test_notebook_routes_require_owner_session(arena):
    from test_team import PASSWORD, login
    with httpx.Client(base_url=arena.url, timeout=60) as owner, httpx.Client(base_url=arena.url, timeout=30) as member:
        r = owner.post('/api/auth/setup', json={'username': 'owner', 'password': PASSWORD})
        assert r.status_code == 200
        csrf = {'X-Arena-CSRF': r.json()['csrf']}
        nb = owner.post('/api/notebooks', json={'name': 'Secure'}, headers=csrf).json()
        nid, cid = nb['id'], nb['cells'][0]['id']
        code = {'source': "open('pwned', 'w').write('x')"}
        # no session: every route is refused, above all execution
        assert httpx.get(arena.url + '/api/notebooks').status_code == 401
        assert httpx.post(arena.url + f'/api/notebooks/{nid}/cells/{cid}/run', json=code).status_code == 401
        assert httpx.post(arena.url + f'/api/notebooks/{nid}/kernel/start').status_code == 401
        assert httpx.post(arena.url + f'/api/notebooks/{nid}/cells/{cid}/ask', json={'text': 'x'}).status_code == 401
        assert httpx.post(arena.url + f'/api/notebooks/{nid}/pdf', json={}).status_code == 401
        assert httpx.get(arena.url + f'/api/notebooks/{nid}/files').status_code == 401
        assert httpx.get(arena.url + f'/api/notebooks/{nid}/files/report.pdf').status_code == 401
        # a session without the CSRF header cannot write a PDF either
        assert owner.post(f'/api/notebooks/{nid}/pdf', json={}).status_code == 403
        # a session without the CSRF header cannot execute
        assert owner.post(f'/api/notebooks/{nid}/cells/{cid}/run', json=code).status_code == 403
        # team members never reach notebooks
        assert owner.post('/api/team/users', json={'username': 'alice', 'password': PASSWORD, 'engine_ids': ['fixture']}, headers=csrf).status_code == 201
        login(member, 'alice')
        assert member.get('/api/notebooks').status_code == 403
        assert member.post(f'/api/notebooks/{nid}/cells/{cid}/run', json=code, headers={'X-Arena-CSRF': member.headers.get('X-Arena-CSRF', '')}).status_code == 403
        assert member.get('/notebook').status_code == 403
        assert member.get(f'/api/notebooks/{nid}/files').status_code == 403
        assert member.get(f'/api/notebooks/{nid}/files/report.pdf').status_code == 403
        assert member.post(f'/api/notebooks/{nid}/pdf', json={}, headers={'X-Arena-CSRF': member.headers.get('X-Arena-CSRF', '')}).status_code == 403
        assert not (arena.data / 'notebooks' / nid / 'pwned').exists()
        # the owner with session + CSRF runs code
        ok = owner.post(f'/api/notebooks/{nid}/cells/{cid}/run', json={'source': '6 * 7'}, headers=csrf)
        assert ok.status_code == 200 and ok.json()['cell']['outputs'][0]['data']['text/plain'] == '42'
        exported = owner.post(f'/api/notebooks/{nid}/pdf', json={}, headers=csrf)
        assert exported.status_code == 201 and owner.get(exported.json()['url']).content.startswith(b'%PDF-')
        # the page shell itself is public like /loom; it holds no data
        assert httpx.get(arena.url + '/notebook').status_code == 200


def test_no_login_owner_executes_only_from_this_machine(tmp_path):
    from test_no_login import USER, PASSWORD, Vault, start, stop
    data = tmp_path / 'data'; data.mkdir()
    Vault(data / 'config.json').setup(USER, PASSWORD, {'engines': []})
    unlock = tmp_path / 'unlock'; unlock.write_text(f'{USER}\n{PASSWORD}\n'); unlock.chmod(0o600)
    proc, url = start(data, unlock, '--no-login')
    try:
        listing = httpx.get(url + '/api/notebooks', timeout=30)
        assert listing.status_code == 200, listing.text
        nid = listing.json()['notebooks'][0]['id']
        cell = httpx.get(url + '/api/notebooks/' + nid).json()['cells'][1]['id']
        # the synthesized owner session is refused when the request names another host (a LAN address, DNS rebinding)
        # (a public DNS name never gets that session at all: 401)
        for host, status in (('192.0.2.10:7860', 403), ('evil.example', 401)):
            r = httpx.post(url + f'/api/notebooks/{nid}/cells/{cell}/run', json={'source': '1'}, headers={'Host': host})
            assert r.status_code == status, (host, r.text)
        ok = httpx.post(url + f'/api/notebooks/{nid}/cells/{cell}/run', json={'source': '6 * 7'}, timeout=120)
        assert ok.status_code == 200 and ok.json()['cell']['outputs'][0]['data']['text/plain'] == '42'
    finally:
        stop(proc)


OWNER_TEXT = 'Show top 50 stocks data in size in s&p'


def test_a_request_in_a_code_cell_is_not_run_but_offered_to_the_model(arena):
    with httpx.Client(base_url=arena.url, timeout=120) as c:
        add_engines(c, MOCK_CHAT)
        nb = c.post('/api/notebooks', json={'name': 'Words'}).json()
        nid, cid = nb['id'], nb['cells'][0]['id']
        cell_url = f'/api/notebooks/{nid}/cells/{cid}'
        ran = c.post(cell_url + '/run', json={'source': OWNER_TEXT}).json()
        assert (ran['cell']['status'], ran['cell']['outputs'], ran['cell']['source']) == ('request', [], OWNER_TEXT)
        assert ran['kernel']['state'] == 'stopped'  # nothing was started for it
        asked = c.post(cell_url + '/ask', json={'text': OWNER_TEXT, 'engine_id': 'chat'}).json()
        assert asked['code'] and asked['chat'][0]['content'] == OWNER_TEXT
        cell = c.get(f'/api/notebooks/{nid}').json()['cells'][0]
        assert cell['source'] == OWNER_TEXT and cell['status'] == 'request'  # only a proposal so far
        forced = c.post(cell_url + '/run', json={'as_python': True}).json()['cell']
        assert forced['status'] == 'error' and forced['outputs'][0]['ename'] == 'SyntaxError'
        typo = c.post(cell_url + '/run', json={'source': 'for i in range(3) print(i)'}).json()['cell']
        assert typo['status'] == 'error' and typo['outputs'][0]['ename'] == 'SyntaxError'
        c.post(cell_url + '/run', json={'source': OWNER_TEXT})
        assert c.patch(cell_url, json={'source': OWNER_TEXT}).json()['status'] == 'request'
        assert c.patch(cell_url, json={'source': 'x = 1'}).json()['status'] == 'idle'


def test_the_request_in_the_cell_is_not_sent_as_its_code(arena, engine):
    with httpx.Client(base_url=arena.url, timeout=60) as c:
        nb = c.post('/api/notebooks', json={'name': 'Words'}).json()
        nid, cid = nb['id'], nb['cells'][0]['id']
        c.patch(f'/api/notebooks/{nid}/cells/{cid}', json={'source': OWNER_TEXT})
        assert c.post(f'/api/notebooks/{nid}/cells/{cid}/ask', json={'text': OWNER_TEXT, 'engine_id': 'fixture'}).status_code == 200
        assert engine.requests[-1]['body']['messages'][-1]['content'] == 'This cell is empty.\n\nRequest: ' + OWNER_TEXT


def test_a_model_that_does_not_answer_names_the_ones_that_do(arena, engine):
    from conftest import free_port
    down = [{'id': name, 'name': name.title(), 'kind': 'tqllm', 'base_url': f'http://127.0.0.1:{free_port()}/v1', 'model': 'm'} for name in ('down', 'also-down')]
    with httpx.Client(base_url=arena.url, timeout=60) as c:
        add_engines(c, *down, MOCK_CHAT, HOSTED)
        nb = c.post('/api/notebooks', json={'name': 'Down'}).json()
        nid, cid = nb['id'], nb['cells'][0]['id']
        before = len(engine.model_requests)

        def ask(engine_id):
            return c.post(f'/api/notebooks/{nid}/cells/{cid}/ask', json={'text': OWNER_TEXT, 'engine_id': engine_id})
        assert ask('chat').status_code == 200 and len(engine.model_requests) == before  # others are only asked after a failure
        failed = ask('down')
        assert failed.status_code == 502
        detail = failed.json()['detail']
        assert detail['message'] == f"Down did not answer at {down[0]['base_url']}. Is it running?"
        assert [e['id'] for e in detail['others']] == ['fixture', 'chat']  # not the one that is down, not the hosted one
        assert len(engine.requests) == 0 and c.get(f'/api/notebooks/{nid}').json()['engine_id'] is None  # nothing was switched
        engine.offline = True
        add_engines(c, *down, HOSTED)
        detail = ask('down').json()['detail']
        assert detail['others'] == [] and 'No other local model answers now.' in detail['message']
