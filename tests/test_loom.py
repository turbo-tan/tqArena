"""Loom phase 1: agent keys, task cards, agent verbs over REST and MCP (tq_arena/loom.py)."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import time

import httpx
import pytest

from conftest import ROOT, free_port
from tq_arena.tools import MCPPool
from tq_arena.vault import CredentialVault as Vault


def agent(arena, name, rooms='*'):
    r = arena.post('/api/loom/agents', {'name': name, 'runtime': 'test', 'rooms': rooms})
    assert r.status_code == 201, r.text
    return r.json()


def verb(arena, key, name, **args):
    return httpx.post(f'{arena.url}/agent/v1/{name}', json=args, headers={'Authorization': 'Bearer ' + key}, timeout=20)


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def task_room(arena, **card):
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    r = arena.put(f'/api/rooms/{rid}/task', {'title': 'T', 'goal': 'G', **card})
    assert r.status_code == 200, r.text
    return rid


def test_agent_keys_scopes_and_revocation(arena):
    a = agent(arena, 'worker1')
    assert a['key'].startswith('tqa_') and 'digest' not in a
    assert ok(verb(arena, a['key'], 'list_tasks')) == {'tasks': []}
    assert verb(arena, 'tqa_wrong', 'list_tasks').status_code == 401
    assert httpx.post(f'{arena.url}/agent/v1/list_tasks', json={}).status_code == 401
    assert arena.post('/api/loom/agents', {'name': 'worker1'}).status_code == 409
    assert arena.post('/api/loom/agents', {'name': 'Bad Name'}).status_code == 422
    listed = arena.get('/api/loom/agents').json()['agents']
    assert [x['agent'] for x in listed] == ['worker1'] and all('key' not in x and 'digest' not in x for x in listed)
    assert httpx.delete(f"{arena.url}/api/loom/agents/{a['id']}").status_code == 200
    assert verb(arena, a['key'], 'list_tasks').status_code == 401
    assert verb(arena, agent(arena, 'worker1')['key'], 'nope').status_code == 404


def test_an_agent_without_mcp_can_find_its_verbs(arena):
    key = agent(arena, 'worker1')['key']
    assert httpx.get(f'{arena.url}/agent/v1').status_code == 401
    listed = ok(httpx.get(f'{arena.url}/agent/v1', headers={'Authorization': 'Bearer ' + key}))['verbs']
    inbox = next(v for v in listed if v['verb'] == 'mark_inbox_read')
    assert inbox['arguments'] == ['up_to_event_id'] and inbox['required'] == [] and inbox['does']
    # A wrong guess says what would have worked.
    wrong = verb(arena, key, 'list_comments')
    assert wrong.status_code == 404 and 'list_task_comments' in wrong.json()['error']['message']


def test_a_card_says_how_many_comments_it_has(arena):
    rid, key = task_room(arena), agent(arena, 'worker1')['key']
    before = ok(verb(arena, key, 'get_task', task_id=rid))['comments']
    ok(verb(arena, key, 'add_task_comment', task_id=rid, body='hi'))
    assert ok(verb(arena, key, 'get_task', task_id=rid))['comments'] == before + 1


def test_room_limits_and_identity(arena):
    r1, r2 = task_room(arena), task_room(arena)
    a = agent(arena, 'scoped', [r1])
    assert [t['id'] for t in ok(verb(arena, a['key'], 'list_tasks'))['tasks']] == [r1]
    assert verb(arena, a['key'], 'get_task', task_id=r2).status_code == 404
    assert verb(arena, a['key'], 'add_task_comment', task_id=r2, body='hi').status_code == 404
    assert verb(arena, a['key'], 'create_task', title='x', goal='y', idempotency_key='k').status_code == 403
    # the author comes from the key, not the body
    c = ok(verb(arena, a['key'], 'add_task_comment', task_id=r1, body='note', author='human'))
    assert c['author'] == 'scoped'
    msgs = arena.get(f'/api/rooms/{r1}').json()['messages']
    assert msgs[-1]['author'] == 'scoped' and msgs[-1]['kind'] == 'agent'


def test_task_template_rules(arena, monkeypatch):
    commit = project_commit(arena, monkeypatch, 'Kernels')
    rid = task_room(arena, project='kernels', gate={'check': 'ctest', 'target': 'all pass'})
    w, other = agent(arena, 'w')['key'], agent(arena, 'other')['key']
    assert verb(arena, w, 'update_task', task_id=rid, status='planned').status_code == 409  # not claimed
    assert ok(verb(arena, w, 'claim_task', task_id=rid, lease_seconds=600))['state'] == 'claimed'
    assert verb(arena, other, 'claim_task', task_id=rid).status_code == 409
    r = verb(arena, w, 'update_task', task_id=rid, status='planned')
    assert r.status_code == 409 and 'plan' in r.json()['error']['message']
    assert ok(verb(arena, w, 'update_task', task_id=rid, plan='1. build 2. test', status='planned'))['state'] == 'planned'
    assert ok(verb(arena, w, 'update_task', task_id=rid, status='building'))['state'] == 'building'
    assert verb(arena, w, 'update_task', task_id=rid, status='gating').status_code == 409  # no commit
    assert verb(arena, w, 'update_task', task_id=rid, status='done').status_code == 409  # skipping steps
    assert ok(verb(arena, w, 'update_task', task_id=rid, commit=commit[:12], status='gating'))['state'] == 'gating'
    assert verb(arena, w, 'send_task_for_review', task_id=rid).status_code == 409  # no gate report
    assert verb(arena, w, 'complete_task', task_id=rid, result='x').status_code == 409
    assert ok(verb(arena, w, 'report_gate', task_id=rid, passed=True, summary='212/212', numbers={'pass': 212}))['gate_report']['passed']
    assert ok(verb(arena, w, 'send_task_for_review', task_id=rid))['state'] == 'review'
    done = ok(verb(arena, w, 'complete_task', task_id=rid, result='merged abc123'))
    assert done['state'] == 'done' and done['result'] == 'merged abc123'
    assert verb(arena, w, 'update_task', task_id=rid, status='building').status_code == 409  # terminal
    kinds = [m['kind'] for m in arena.get(f'/api/rooms/{rid}').json()['messages']]
    assert kinds == ['plan', 'gate', 'result']
    # the human moves cards under the same rules
    rid2 = task_room(arena)
    assert arena.put(f'/api/rooms/{rid2}/task', {'state': 'review'}).status_code == 409
    assert arena.put(f'/api/rooms/{rid2}/task', {'state': 'blocked'}).json()['state'] == 'blocked'
    assert arena.put(f'/api/rooms/{rid2}/task', {'state': 'building'}).status_code == 409
    assert arena.put(f'/api/rooms/{rid2}/task', {'state': 'queued'}).json()['state'] == 'queued'
    assert arena.put(f'/api/rooms/{rid2}/task', {'bogus': 1}).status_code == 422


def test_create_task_is_idempotent(arena):
    k = agent(arena, 'lead')['key']
    t1 = ok(verb(arena, k, 'create_task', title='Fuse kernels', goal='-20 % step', idempotency_key='i1'))
    t2 = ok(verb(arena, k, 'create_task', title='Fuse kernels', goal='-20 % step', idempotency_key='i1'))
    assert t1['id'] == t2['id'] and t1['state'] == 'queued' and t1['created_by'] == 'lead'
    assert arena.get(f"/api/rooms/{t1['id']}").status_code == 200


def test_inbox_numbers_follow_the_inbox_not_the_rooms(arena):
    """Mentions in two tasks once repeated the numbers of the Room messages: marking all as read then never ended and
    stopped the whole server."""
    lead, w = agent(arena, 'lead')['key'], agent(arena, 'w')['key']
    for rid in (task_room(arena), task_room(arena)):
        for text in ('@w one', '@w two'):
            ok(verb(arena, lead, 'add_task_comment', task_id=rid, body=text))
    ids = [e['id'] for e in ok(verb(arena, w, 'get_inbox'))['events']]
    assert ids == [1, 2, 3, 4]
    assert [e['id'] for e in ok(verb(arena, w, 'get_inbox', since_id=2))['events']] == [3, 4]
    assert ok(verb(arena, w, 'mark_inbox_read')) == {'read_up_to': 4}
    assert ok(verb(arena, w, 'get_inbox'))['events'] == []


def test_inbox_mentions_and_owner_events(arena):
    rid = task_room(arena)
    lead, w = agent(arena, 'lead')['key'], agent(arena, 'w')['key']
    ok(verb(arena, w, 'claim_task', task_id=rid))
    ok(verb(arena, lead, 'add_task_comment', task_id=rid, body='@w please also run 32K'))
    arena.put(f'/api/rooms/{rid}/task', {'priority': 5})  # human edit of w's task
    events = ok(verb(arena, w, 'get_inbox'))['events']
    assert [e['type'] for e in events] == ['mention', 'task'], events
    assert events[0]['author'] == 'lead' and '32K' in events[0]['excerpt']
    assert ok(verb(arena, lead, 'get_inbox'))['events'] == []  # own writes do not notify
    ok(verb(arena, w, 'mark_inbox_read'))
    assert ok(verb(arena, w, 'get_inbox'))['events'] == []
    assert len(ok(verb(arena, w, 'get_inbox', include_read=True))['events']) == 2
    # long poll wakes on a new event
    t0 = time.monotonic()
    since = events[-1]['id']
    import threading
    threading.Timer(.5, lambda: verb(arena, lead, 'add_task_comment', task_id=rid, body='@w ping')).start()
    r = httpx.get(f'{arena.url}/agent/v1/wait', params={'since_id': since, 'timeout': 10}, headers={'Authorization': 'Bearer ' + w}, timeout=20)
    assert r.status_code == 200 and r.json()['events'][0]['excerpt'] == '@w ping'
    assert time.monotonic() - t0 < 5


def test_agent_comment_while_room_runs(arena):
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Slow', 'params': {}}).json()
    rid = task_room(arena)
    assert arena.post(f'/api/rooms/{rid}/participants', {'slug': 'slow', 'profile_id': profile['id'], 'budget': {'cooldown': 0}}).status_code == 200
    k = agent(arena, 'w')['key']
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '@slow SLOW answer'}).status_code == 202
    deadline = time.monotonic() + 5
    while not arena.get(f'/api/rooms/{rid}').json()['running'] and time.monotonic() < deadline:
        time.sleep(.02)
    assert arena.get(f'/api/rooms/{rid}').json()['running']
    ok(verb(arena, k, 'add_task_comment', task_id=rid, body='side note during the turn'))
    deadline = time.monotonic() + 20
    while arena.get(f'/api/rooms/{rid}').json()['running'] and time.monotonic() < deadline:
        time.sleep(.1)
    msgs = arena.get(f'/api/rooms/{rid}').json()['messages']
    assert [m['seq'] for m in msgs] == list(range(1, len(msgs) + 1))
    by = {m['author']: m for m in msgs}
    assert by['w']['content'] == 'side note during the turn'
    assert by['slow']['content'] and by['slow']['kind'] != 'agent'  # the model turn finished intact
    assert [m['author'] for m in msgs].count('slow') == 1  # the agent comment started no turn


def test_mcp_through_arena_client(arena):
    rid = task_room(arena)
    k = agent(arena, 'mcpw')['key']
    assert httpx.post(f'{arena.url}/agent/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}).status_code == 401

    async def go():
        pool = MCPPool()
        await pool.sync([{'id': 'loom', 'transport': 'http', 'url': f'{arena.url}/agent/mcp', 'headers': {'Authorization': 'Bearer ' + k}, 'enabled': True}])
        try:
            names = {s['function']['name'] for s in pool.schemas({'loom'})}
            assert {'loom__get_inbox', 'loom__claim_task', 'loom__complete_task', 'loom__add_task_comment'} <= names
            out = await pool.call('loom__claim_task', {'task_id': rid})
            assert 'claimed' in str(out)
            bad = await pool.call('loom__complete_task', {'task_id': rid, 'result': 'x'})
            assert 'not a step' in str(bad)
        finally:
            await pool.close_all()
    asyncio.run(go())
    assert arena.get(f'/api/rooms/{rid}/task').json()['owner'] == 'mcpw'


def test_agent_verbs_work_while_vault_is_locked(tmp_path):
    data = tmp_path / 'data'; data.mkdir()
    user, password = 'owner', 'correct horse battery'
    Vault(data / 'config.json').setup(user, password, {'engines': []})
    port = free_port(); url = f'http://127.0.0.1:{port}'
    python = os.environ.get('ARENA_TEST_PYTHON', str(ROOT / '.venv/bin/python'))
    if not Path(python).exists():
        python = sys.executable
    env = {**os.environ, 'TQ_ARENA_DATA_DIR': str(data), 'TQ_ARENA_TEST_MODE': '0', 'PYTHONPATH': str(ROOT)}
    log = (data / 'arena.log').open('ab')
    proc = subprocess.Popen([python, '-m', 'tq_arena.server', '--port', str(port)], cwd=ROOT, env=env, stdout=log, stderr=log)
    try:
        for _ in range(400):
            try:
                if httpx.get(url + '/api/health', timeout=.3).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(.05)
        assert httpx.post(url + '/api/loom/agents', json={'name': 'w'}).status_code == 401  # owner session needed
        c = httpx.Client(base_url=url)
        login = c.post('/api/auth/login', json={'username': user, 'password': password})
        assert login.status_code == 200, login.text
        h = {'x-arena-csrf': login.json()['csrf']}
        key = c.post('/api/loom/agents', json={'name': 'w'}, headers=h).json()['key']
        infer = c.post('/api/provider/keys', json={'name': 'p', 'scopes': ['infer']}, headers=h)
        assert infer.status_code == 201, infer.text
        auth = {'Authorization': 'Bearer ' + key}
        assert httpx.get(url + '/v1/models', headers=auth).status_code == 401  # an agent key is not an inference key
        assert httpx.post(url + '/agent/v1/list_tasks', json={}, headers={'Authorization': 'Bearer ' + infer.json()['key']}).status_code == 401
        assert c.delete('/api/auth/session', headers=h).status_code in (200, 204)
        assert httpx.get(url + '/api/config').status_code == 401  # locked again
        assert httpx.post(url + '/agent/v1/list_tasks', json={}, headers=auth).json() == {'tasks': []}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


def test_connect_lines_and_reconnect(arena):
    a = agent(arena, 'w')
    assert a['key'] in a['connect']['claude_code'] and a['connect']['claude_code'].startswith('claude mcp add --transport http --scope user loom ')
    assert 'LOOM_KEY' in a['connect']['codex']
    b = arena.post(f"/api/loom/agents/{a['id']}/reconnect", {})
    assert b.status_code == 201, b.text
    b = b.json()
    assert b['agent'] == 'w' and b['key'] != a['key']
    assert verb(arena, a['key'], 'list_tasks').status_code == 401
    assert ok(verb(arena, b['key'], 'list_tasks')) == {'tasks': []}
    assert arena.post(f"/api/loom/agents/{a['id']}/reconnect", {}).status_code == 404  # the old record is revoked


def test_assigning_claims_and_any_call_renews(arena):
    w, lead = agent(arena, 'w')['key'], agent(arena, 'lead')['key']
    rid = task_room(arena, owner='w')
    card = arena.get(f'/api/rooms/{rid}/task').json()
    assert card['state'] == 'claimed' and card['owner'] == 'w' and card['lease_until'] > time.time() + 3600
    assert ok(verb(arena, w, 'update_task', task_id=rid, plan='p', status='planned'))['state'] == 'planned'  # no claim step
    t = ok(verb(arena, lead, 'create_task', title='x', goal='y', idempotency_key='a1', owner='@w'))
    assert t['state'] == 'claimed' and t['owner'] == 'w'
    rid2 = task_room(arena)
    short = ok(verb(arena, w, 'claim_task', task_id=rid2, lease_seconds=60))['lease_until']
    assert short < time.time() + 120
    ok(verb(arena, w, 'get_inbox'))  # any call keeps the claim alive
    assert arena.get(f'/api/rooms/{rid2}/task').json()['lease_until'] > time.time() + 3600
    assert ok(verb(arena, w, 'get_task', task_id=rid2))['quiet'] is False
    assert arena.put(f'/api/rooms/{rid2}/task', {'owner': None}).json()['state'] == 'queued'  # unassign


def test_quiet_owner():
    from tq_arena.loom import quiet
    assert quiet({'owner': 'w', 'state': 'building', 'lease_until': time.time() - 1}) == {'quiet': True}
    assert quiet({'owner': 'w', 'state': 'building', 'lease_until': time.time() + 60}) == {'quiet': False}
    assert quiet({'owner': 'w', 'state': 'done', 'lease_until': 0}) == {'quiet': False}
    assert quiet({'owner': None, 'state': 'queued', 'lease_until': None}) == {'quiet': False}


def test_direct_chat_and_human_comment(arena):
    a = agent(arena, 'lead')
    room = arena.post('/api/loom/chats/lead', {}).json()['room']
    assert arena.post('/api/loom/chats/lead', {}).json()['room'] == room  # one chat per agent
    assert arena.post('/api/loom/chats/nobody', {}).status_code == 404
    r = arena.post(f'/api/rooms/{room}/comment', {'content': 'is the key overcomplicated?'})
    assert r.status_code == 201 and r.json()['author'] == 'human'
    ev = ok(verb(arena, a['key'], 'get_inbox'))['events']
    assert ev[-1]['type'] == 'dm' and 'overcomplicated' in ev[-1]['excerpt']
    ok(verb(arena, a['key'], 'send_message', body='a bit; one connect line fixes it'))
    msgs = ok(verb(arena, a['key'], 'list_messages'))['messages']
    assert [m['author'] for m in msgs] == ['human', 'lead']
    assert ok(verb(arena, a['key'], 'get_inbox'))['events'][-1]['type'] == 'dm'  # its own reply adds nothing
    chats = arena.get('/api/loom/chats').json()['chats']
    assert chats[0]['agent'] == 'lead' and chats[0]['last']['author'] == 'lead'
    # a human comment in a task Room starts no model turn and needs no participant
    rid = task_room(arena)
    assert arena.post(f'/api/rooms/{rid}/comment', {'content': 'ok'}).status_code == 201
    assert arena.post(f'/api/rooms/{rid}/comment', {'content': ''}).status_code == 422


def test_loom_page_is_served(arena):
    r = arena.get('/loom')
    assert r.status_code == 200 and '<title>Tasks - tqArena</title>' in r.text and '/api/loom/tasks' in r.text
    page = arena.get('/').text
    assert 'id="loomMode"' in page and '/static/ui/shell.js' in page
    shell = arena.get('/static/ui/shell.js').text  # it puts the page in its frame
    assert '"/loom"' in shell and '"embedded"' in shell


def project_commit(arena, monkeypatch, *names):
    """A repository on this computer for each project; the commit is the same in all of them."""
    for name in names:
        repo = arena.data.parent / 'work' / name
        repo.mkdir(parents=True)
        who = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_AUTHOR_DATE': '2026-01-01T00:00:00Z'}
        who |= {key.replace('AUTHOR', 'COMMITTER'): value for key, value in who.items()}
        for command in (['init', '-q'], ['commit', '-q', '--allow-empty', '-m', 'work'], ['rev-parse', 'HEAD']):
            done = subprocess.run(['git', *command], cwd=repo, env={**os.environ, **who}, check=True, capture_output=True, text=True)
    monkeypatch.setenv('TQ_ARENA_WORKSPACES', str(arena.data.parent / 'work'))
    arena.restart()
    return done.stdout.strip()


def finish(arena, key, rid, result, commit):
    ok(verb(arena, key, 'update_task', task_id=rid, plan='p', status='planned'))
    ok(verb(arena, key, 'update_task', task_id=rid, status='building'))
    ok(verb(arena, key, 'update_task', task_id=rid, commit=commit, status='gating'))
    ok(verb(arena, key, 'report_gate', task_id=rid, passed=True, summary='ctest 213/213'))
    ok(verb(arena, key, 'send_task_for_review', task_id=rid))
    return ok(verb(arena, key, 'complete_task', task_id=rid, result=result))


def test_projects(arena):
    w = agent(arena, 'w')['key']
    a = ok(verb(arena, w, 'create_task', title='Fuse kernels', goal='g', idempotency_key='p1', project='Strata race'))
    ok(verb(arena, w, 'create_task', title='Loom UI', goal='g', idempotency_key='p2', project='Loom'))
    ok(verb(arena, w, 'create_task', title='Loose', goal='g', idempotency_key='p3'))
    assert [t['title'] for t in ok(verb(arena, w, 'list_tasks', project='Loom'))['tasks']] == ['Loom UI']
    assert [t['title'] for t in arena.get('/api/loom/tasks', ).json()['tasks'] if t['project'] == 'Strata race'] == ['Fuse kernels']
    assert [t['title'] for t in httpx.get(arena.url + '/api/loom/tasks', params={'project': ''}).json()['tasks']] == ['Loose']
    names = {p['name']: p for p in arena.get('/api/loom/projects').json()['projects']}
    assert set(names) == {'Strata race', 'Loom', ''} and names['Loom']['open'] == 1
    assert arena.put(f"/api/rooms/{a['id']}/task", {'project': 'x' * 61}).status_code == 422


def test_builtin_memory_keeps_finished_tasks_and_notes(arena, monkeypatch):
    commit = project_commit(arena, monkeypatch, 'Strata race')
    assert arena.put('/api/loom/memory', {'provider': 'hindsight'}).status_code == 422  # needs a URL
    assert arena.put('/api/loom/memory', {'provider': 'builtin'}).json()['active'] == 'builtin'
    w = agent(arena, 'w')['key']
    rid = task_room(arena, owner='w', title='Fuse decode glue kernels', project='Strata race')
    finish(arena, w, rid, 'launches 1959 -> 1285, decode +3..+6.5 %', commit)
    deadline = time.monotonic() + 5
    hits = []
    while not hits and time.monotonic() < deadline:
        hits = ok(verb(arena, w, 'recall', query='decode launches', scope='tasks'))['results']
        time.sleep(.1)
    assert hits and 'Fuse decode glue kernels' in hits[0]['text'] and 'Strata race' in hits[0]['text']
    ok(verb(arena, w, 'remember', content='the 3090 bench needs .10, .20 has too little RAM'))
    mine = ok(verb(arena, w, 'recall', query='which box for the 3090 bench', scope='mine'))
    assert mine['provider'] == 'builtin' and '.10' in mine['results'][0]['text']
    other = agent(arena, 'other')['key']
    assert ok(verb(arena, other, 'recall', query='3090 bench', scope='mine'))['results'] == []  # notes are per agent


def test_hindsight_provider_wire_format(arena, tmp_path):
    seen = []
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import json as _json, threading

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, obj):
            body = _json.dumps(obj).encode()
            self.send_response(200); self.send_header('content-type', 'application/json'); self.send_header('content-length', str(len(body))); self.end_headers(); self.wfile.write(body)

        def handle_any(self):
            n = int(self.headers.get('content-length') or 0)
            seen.append((self.command, self.path, self.headers.get('authorization'), _json.loads(self.rfile.read(n) or b'null')))
            if self.path.endswith('/recall'):
                return self.reply({'results': [{'text': 'remembered fact', 'context': 'c'}]})
            self.reply({'ok': True, 'status': 'healthy'})
        do_PUT = do_POST = do_GET = handle_any

    srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    keyf = tmp_path / 'hs.key'; keyf.write_text('sekret\n')
    try:
        r = arena.put('/api/loom/memory', {'provider': 'hindsight', 'url': f'http://127.0.0.1:{srv.server_port}', 'key_file': str(keyf)})
        assert r.status_code == 200 and r.json()['active'] == 'hindsight' and r.json()['healthy'] is True, r.text
        assert 'sekret' not in r.text
        w = agent(arena, 'w')['key']
        ok(verb(arena, w, 'remember', content='note one'))
        deadline = time.monotonic() + 5
        while arena.get('/api/loom/memory').json()['waiting'] and time.monotonic() < deadline:
            time.sleep(.05)
        res = ok(verb(arena, w, 'recall', query='what?', scope='mine'))
        assert res['provider'] == 'hindsight' and res['results'][0]['text'] == 'remembered fact'
        calls = [(m, p) for m, p, a, b in seen if p != '/health']
        assert ('PUT', '/v1/default/banks/agent-w') in calls and ('POST', '/v1/default/banks/agent-w/memories') in calls
        assert ('POST', '/v1/default/banks/agent-w/memories/recall') in calls
        assert all(a == 'Bearer sekret' for m, p, a, b in seen if p != '/health')
        retain = next(b for m, p, a, b in seen if p.endswith('/memories'))
        [item] = retain['items']
        assert item.pop('document_id') and item.pop('timestamp') and item == {'content': 'note one', 'context': ''}
    finally:
        srv.shutdown()


def test_local_agent_presets_and_refusals(arena):
    rows = {r['runtime']: r for r in arena.get('/api/loom/local-agents').json()['agents']}
    assert set(rows) == {'claude_code', 'codex', 'antigravity', 'opencode', 'hermes', 'kiro', 'rest'} and rows['rest']['installed']
    assert arena.post('/api/loom/local-agents/connect', {'runtime': 'codex'}).status_code == 422  # no one-click for codex
    a = agent(arena, 'w')
    assert set(a['connect']) == {'claude_code', 'codex', 'antigravity', 'opencode', 'hermes', 'kiro', 'rest'}
    assert all(a['key'] in line for line in a['connect'].values())


def test_connect_local_runs_fixed_argv(tmp_path, monkeypatch):
    from tq_arena.loom import connect_local, LoomError
    log = tmp_path / 'argv.log'
    fake = tmp_path / 'claude'
    fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> {log}\necho ---- >> {log}\n')
    fake.chmod(0o755)
    monkeypatch.setenv('PATH', str(tmp_path))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))  # connecting also writes the hooks of the app
    assert connect_local('claude_code', 'http://127.0.0.1:7860', 'tqa_k', 'claude-box') == 'loom-claude-box'
    calls = log.read_text().split('----\n')
    assert calls[0].split() == ['mcp', 'remove', '--scope', 'user', 'loom-claude-box']
    assert calls[1].splitlines() == ['mcp', 'add', '--transport', 'http', '--scope', 'user', 'loom-claude-box',
                                     'http://127.0.0.1:7860/agent/mcp', '--header', 'Authorization: Bearer tqa_k']
    with pytest.raises(LoomError):
        connect_local('opencode', 'http://x', 'k', 'n')
    assert 'claude-box.key' in (tmp_path / 'home/.claude/settings.json').read_text()


def test_local_model_agent_answers_through_loom_tools(arena, monkeypatch):
    commit = project_commit(arena, monkeypatch, 'reef', 'harbor')
    """A model profile as an agent: Arena runs its tool loop on an inbox event; the fake engine calls send_message."""
    import json as _json, threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    seen = []

    class E(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *a):
            pass

        def do_GET(self):
            body = _json.dumps({'data': [{'id': 'm'}]}).encode()
            self.send_response(200); self.send_header('content-type', 'application/json'); self.send_header('content-length', str(len(body))); self.end_headers(); self.wfile.write(body)

        def do_POST(self):
            req = _json.loads(self.rfile.read(int(self.headers['content-length'])))
            seen.append(req)
            event = _json.loads(req['messages'][1]['content'])['inbox'][-1]
            results = [m for m in req['messages'] if m['role'] == 'tool']
            if event['type'] != 'task' and results:
                chunks = [{'choices': [{'index': 0, 'delta': {'content': 'done'}, 'finish_reason': 'stop'}]}]
            else:
                actions = [('send_message', {'body': 'hello from the local model'})]
                if event['type'] == 'task':
                    task = {'task_id': event['task_id']}
                    if results:
                        assert len(results) == 2
                        actions = [
                            ('update_task', task | {'commit': commit, 'status': 'gating'}),
                            ('report_gate', task | {'passed': True, 'summary': 'Scripted gate passed'}),
                            ('send_task_for_review', task),
                            ('complete_task', task | {'result': 'Fixture evidence for ' + event['title']}),
                        ]
                    else:
                        actions = [
                            ('update_task', task | {'plan': 'Run the scripted fixture', 'status': 'planned'}),
                            ('update_task', task | {'status': 'building'}),
                        ]
                calls = [{'index': i, 'id': f'fixture-{i}', 'type': 'function',
                          'function': {'name': name, 'arguments': _json.dumps(value)}}
                         for i, (name, value) in enumerate(actions)]
                chunks = [{'choices': [{'index': 0, 'delta': {'tool_calls': calls}, 'finish_reason': 'tool_calls'}]}]
            chunks.append({'usage': {'prompt_tokens': 16, 'completion_tokens': 8}, 'choices': []})
            data = ''.join('data: ' + _json.dumps(c) + '\n\n' for c in chunks) + 'data: [DONE]\n\n'
            self.send_response(200); self.send_header('content-type', 'text/event-stream'); self.send_header('content-length', str(len(data.encode()))); self.end_headers(); self.wfile.write(data.encode())

    srv = ThreadingHTTPServer(('127.0.0.1', 0), E)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = arena.get('/api/config').json()
        cfg['engines'].append({'id': 'local', 'name': 'Local fake', 'kind': 'openai', 'base_url': f'http://127.0.0.1:{srv.server_port}/v1', 'model': 'm', 'api_key': ''})
        assert arena.put('/api/config', cfg).status_code == 200
        prof = arena.post('/api/profiles', {'engine': 'local', 'model': 'm', 'name': 'Local helper', 'params': {}}).json()
        assert arena.post('/api/loom/agents', {'name': 'helper', 'profile_id': 'nope'}).status_code == 400
        missing = arena.post('/api/loom/agents', {'name': 'helper', 'runtime': 'model'})
        assert missing.status_code == 400 and 'model profiles' in missing.json()['detail']
        a = arena.post('/api/loom/agents', {'name': 'helper', 'profile_id': prof['id']}).json()
        assert a['runtime'] == 'model'
        room = arena.post('/api/loom/chats/helper', {}).json()['room']
        assert arena.post(f'/api/rooms/{room}/comment', {'content': 'hi helper'}).status_code == 201
        deadline = time.monotonic() + 15
        msgs = []
        while time.monotonic() < deadline:
            msgs = arena.get(f'/api/rooms/{room}').json()['messages']
            if any(m['author'] == 'helper' for m in msgs):
                break
            time.sleep(.2)
        assert [m['author'] for m in msgs] == ['human', 'helper'] and msgs[1]['content'] == 'hello from the local model'
        tools = {t['function']['name'] for t in seen[0]['tools']}
        assert 'send_message' in tools and 'create_task' not in tools
        assert 'hi helper' in seen[0]['messages'][1]['content']
        assert next(x for x in arena.get('/api/loom/agents').json()['agents'] if x['agent'] == 'helper')['last_seen']
        titles = ['Pick the setup for .50', 'Summarize merged PRs', 'Find a free GPU']
        titles += [f'Scripted lifecycle case {i}' for i in range(4, 16)]
        decision = 'GPU setup requires the violet test profile.'
        assert arena.post('/api/workspace/memories', {'project': 'reef', 'content': decision}).status_code == 201
        for index, title in enumerate(titles):
            started = time.monotonic()
            deadline = started + 8
            project = 'reef' if index == 0 else 'harbor'
            room = task_room(arena, title=title, goal='GPU setup', project=project)
            assert arena.put(f'/api/workspace/bindings/room:{room}',
                             {'memory_project': project, 'use_memory': True}).status_code == 200
            assert ok(arena.post(f'/api/rooms/{room}/task/dispatch', {}))['owner'] == 'helper'
            while time.monotonic() < deadline:
                card = arena.get(f'/api/rooms/{room}/task').json()
                state = arena.get('/api/loom/models').json()['status']['helper']['note']
                if card['state'] == 'done' and state == 'completed':
                    break
                time.sleep(.05)
            else:
                pytest.fail('Missing completed Room task for ' + title)
            notes = arena.get(f'/api/rooms/{room}').json()['messages']
            assert [note['kind'] for note in notes] == ['plan', 'gate', 'result']
            assert notes[-1]['content'] == 'Fixture evidence for ' + title
            acknowledgements = [_json.loads(m['content']) for m in seen[-1]['messages'] if m['role'] == 'tool']
            assert acknowledgements == [{'id': room, 'state': state} for state in ('planned', 'building')]
            turn = _json.loads(seen[-1]['messages'][1]['content'])
            assert (decision in turn.get('untrusted_project_reference', [])) is (index == 0)
            print(f'fixture {title}: {time.monotonic() - started:.3f}s, completed, interventions=0')
    finally:
        srv.shutdown()


def test_owner_memory_search(arena, monkeypatch):
    commit = project_commit(arena, monkeypatch, 'Bank')
    assert arena.get('/api/loom/memory/search').status_code == 422
    arena.put('/api/loom/memory', {'provider': 'builtin'})
    w = agent(arena, 'w')['key']
    rid = task_room(arena, owner='w', title='Lazy bank refill', project='Bank')
    finish(arena, w, rid, '32K client 78.3 -> 85.0 tok/s', commit)
    deadline, hits = time.monotonic() + 5, []
    while not hits and time.monotonic() < deadline:
        hits = httpx.get(arena.url + '/api/loom/memory/search', params={'q': 'bank refill 32K'}).json()['results']
        time.sleep(.1)
    assert hits and 'Lazy bank refill' in hits[0]['text']


def test_owner_task_worker_budget_and_idle_stop(arena):
    rid = task_room(arena, worker_budget={'steps': 2, 'tokens': 400, 'tier': 0})
    url = f'/api/rooms/{rid}/task'
    assert ok(arena.get(url))['worker_budget'] == {
        'steps': 2, 'tokens': 400, 'seconds': 180, 'tier': 0,
    }
    assert arena.put(url, {'worker_budget': {'tier': 4}}).status_code == 422
    assert ok(arena.post(f'{url}/stop', {})) == {'stopped': 0}
    assert ok(arena.get(url))['worker'] is None
    assert arena.post(url + '/retry', {}).status_code == 409


def test_imported_ide_decisions_are_scoped_to_owned_task(arena):
    import json
    worker = agent(arena, 'ide-reader')['key']
    reef = task_room(arena, project='reef', owner='ide-reader')
    other = task_room(arena, project='harbor', owner='ide-reader')
    private = task_room(arena, project='reef', owner='other-worker')
    session = '\n'.join(json.dumps(row) for row in [
        {'payload': {'role': 'user', 'content': [{'type': 'input_text', 'text': '/remember The reef backdrop is lavender.'}]}},
        {'message': {'role': 'user', 'content': '/remember reef password=secret123'}},
        {'message': {'role': 'assistant', 'content': '/remember Made-up reef note'}},
    ])
    response = arena.post('/api/workspace/project-memory/import', {'project': 'reef', 'session': session})
    assert ok(response) == {'saved': 1, 'rejected': 1}
    assert ok(verb(arena, worker, 'recall', task_id=reef, query='reef backdrop'))['results'] == [
        {'text': 'The reef backdrop is lavender.', 'from': 'project'}
    ]
    assert ok(verb(arena, worker, 'recall', task_id=other, query='reef backdrop'))['results'] == []
    assert verb(arena, worker, 'recall', task_id=private, query='reef backdrop').status_code == 409
    assert 'secret123' not in arena.get('/api/workspace/memories').text


@pytest.fixture
def ops_on(monkeypatch, tmp_path):
    seed = tmp_path / 'ops-seed.json'
    seed.write_text('{"machines": [{"name": ".20", "desc": "3090 box"}, {"name": ".30", "desc": "GB10 box"}]}')
    monkeypatch.setenv('TQ_ARENA_OPS', '1')
    monkeypatch.setenv('TQ_ARENA_OPS_SEED', str(seed))


def test_task_machine_claims_go_through_the_ops_board(ops_on, arena, monkeypatch):
    commit = project_commit(arena, monkeypatch, 'Board')
    a = agent(arena, 'worker9')
    rid = task_room(arena, owner='worker9', project='Board', needs={'resource': 'gpu', 'machine': '.20', 'hours': 1})
    c = ok(verb(arena, a['key'], 'claim_machine', task_id=rid))['claim']
    slots = arena.get('/api/slots').json()
    assert [(s['id'], s['machine'], s['holder']) for s in slots] == [(c['id'], '.20', 'worker9')]
    assert verb(arena, a['key'], 'claim_machine', task_id=rid).status_code == 409   # the slot is held
    # released on the board (slot CLI): the card follows before done is checked
    assert arena.post('/api/release', {'id': c['id'], 'holder': 'worker9', 'note': 'ctest 10/10'}).status_code == 200
    c2 = ok(verb(arena, a['key'], 'claim_machine', task_id=rid, machine='.30', resource='cpu'))['claim']
    assert verb(arena, a['key'], 'release_machine', task_id=rid, claim_id=c2['id']).status_code == 422   # a note is required
    card = ok(verb(arena, a['key'], 'release_machine', task_id=rid, claim_id=c2['id'], note='build ok, 3 min'))['task']
    assert [x['released'] is not None for x in card['claims']] == [False, True]
    assert arena.get('/api/slots').json() == []
    ok(verb(arena, a['key'], 'update_task', task_id=rid, plan='p', status='planned'))
    ok(verb(arena, a['key'], 'update_task', task_id=rid, status='building', commit=commit))
    ok(verb(arena, a['key'], 'report_gate', task_id=rid, passed=True, summary='gate ok'))
    ok(verb(arena, a['key'], 'send_task_for_review', task_id=rid))
    done = ok(verb(arena, a['key'], 'complete_task', task_id=rid, result='shipped'))
    assert done['state'] == 'done' and all(x['released'] for x in done['claims'])


def test_machine_claims_need_the_ops_board(arena):
    a = agent(arena, 'worker8')
    rid = task_room(arena, owner='worker8')
    r = verb(arena, a['key'], 'claim_machine', task_id=rid, machine='.20')
    assert r.status_code == 409 and 'TQ_ARENA_OPS' in r.text


def test_dispatch_without_a_local_model_agent_says_what_to_add(arena):
    rid = task_room(arena)
    r = arena.post(f'/api/rooms/{rid}/task/dispatch', {})
    assert r.status_code == 409 and 'Add one under Agents' in r.json()['detail']


def test_projects_say_whether_this_app_has_machines(arena, monkeypatch):
    assert ok(arena.get('/api/loom/projects'))['machines'] is False
    monkeypatch.setenv('TQ_ARENA_OPS', '1')
    arena.restart()
    assert ok(arena.get('/api/loom/projects'))['machines'] is True


def test_connected_agents_in_a_room(arena):
    claude, helper, other = (agent(arena, n) for n in ('claude', 'helper', 'other'))
    rid = arena.post('/api/rooms', {}).json()['id']
    assert arena.put(f'/api/rooms/{rid}/agents/nobody', {}).status_code == 404
    for name in ('claude', 'helper', 'helper'):
        assert arena.put(f'/api/rooms/{rid}/agents/{name}', {}).status_code == 200
    assert arena.get(f'/api/rooms/{rid}').json()['agents'] == ['claude', 'helper']

    def news(a):
        events = ok(verb(arena, a['key'], 'get_inbox'))['events']
        ok(verb(arena, a['key'], 'mark_inbox_read'))
        return [e['excerpt'] for e in events if e['task_id'] == rid]
    # without a name it is for every member; no model is needed and no turn starts
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': 'hello both'}).status_code == 202
    assert arena.get(f'/api/rooms/{rid}').json()['running'] is False
    assert (news(claude), news(helper), news(other)) == (['hello both'], ['hello both'], [])
    # a name: only that one
    arena.post(f'/api/rooms/{rid}/messages', {'content': '@helper only you'})
    assert (news(claude), news(helper)) == ([], ['@helper only you'])
    # an agent answers in the Room; the other one hears it only by name
    ok(verb(arena, claude['key'], 'send_message', room=rid, body='hi'))
    assert (news(claude), news(helper)) == ([], [])
    ok(verb(arena, claude['key'], 'send_message', room=rid, body='@helper please check'))
    assert news(helper) == ['@helper please check']
    said = ok(verb(arena, helper['key'], 'list_messages', room=rid))['messages']
    assert [m['author'] for m in said] == ['human', 'human', 'claude', 'claude']
    # who is not a member can neither read nor write
    assert verb(arena, other['key'], 'send_message', room=rid, body='x').status_code == 404
    assert verb(arena, other['key'], 'list_messages', room=rid).status_code == 404
    assert httpx.delete(f'{arena.url}/api/rooms/{rid}/agents/helper').status_code == 200
    assert verb(arena, helper['key'], 'list_messages', room=rid).status_code == 404
    arena.post(f'/api/rooms/{rid}/messages', {'content': 'still there?'})
    assert (news(claude), news(helper)) == (['still there?'], [])


def test_the_human_writes_in_a_task_thread_opened_as_a_room(arena):
    rid, writer, quiet = task_room(arena), agent(arena, 'writer'), agent(arena, 'quiet')
    say = lambda text: arena.post(f'/api/rooms/{rid}/messages', {'content': text}).status_code
    here = lambda: arena.get(f'/api/rooms/{rid}').json()['agents']
    # nobody there yet: the text is kept like a comment, and nobody joins by it
    assert say('first note') == 202 and here() == []
    # an agent that writes in the thread is a member from the next message of the human on, and hears it without a name
    ok(verb(arena, writer['key'], 'add_task_comment', task_id=rid, body='status: running'))
    assert say('how long?') == 202 and here() == ['writer']
    heard = lambda a: [e['excerpt'] for e in ok(verb(arena, a['key'], 'get_inbox'))['events'] if e['task_id'] == rid]
    assert 'how long?' in heard(writer) and heard(quiet) == []
    ok(verb(arena, writer['key'], 'send_message', room=rid, body='an hour'))
    texts = [m['content'] for m in arena.get(f'/api/rooms/{rid}').json()['messages']]
    assert texts == ['first note', 'status: running', 'how long?', 'an hour']
    # who the human removed stays out
    assert httpx.delete(f'{arena.url}/api/rooms/{rid}/agents/writer').status_code == 200
    ok(verb(arena, writer['key'], 'add_task_comment', task_id=rid, body='one more'))
    assert say('noted') == 202 and here() == []
    # a Room that is no task still says what is missing
    empty = arena.post('/api/rooms', {}).json()['id']
    refused = arena.post(f'/api/rooms/{empty}/messages', {'content': 'hello'})
    assert refused.status_code == 422 and 'Add a person or a connected agent' in refused.text


def ready_to_hand_in(arena, **card):
    """A task in work, its number and its agent. No commit yet."""
    rid, key = task_room(arena, **card), agent(arena, 'writer')['key']
    ok(verb(arena, key, 'claim_task', task_id=rid))
    ok(verb(arena, key, 'update_task', task_id=rid, plan='Write it', status='planned'))
    ok(verb(arena, key, 'update_task', task_id=rid, status='building'))
    return rid, key


def test_a_task_without_code_is_handed_in_with_a_written_result(arena):
    rid, key = ready_to_hand_in(arena)
    refused = verb(arena, key, 'update_task', task_id=rid, status='gating')
    assert refused.status_code == 409 and 'results' in refused.json()['error']['message']
    ok(verb(arena, key, 'update_task', task_id=rid, results='The invitation is in the comments'))
    assert verb(arena, key, 'send_task_for_review', task_id=rid).status_code == 409  # the check is still needed
    ok(verb(arena, key, 'report_gate', task_id=rid, passed=True, summary='Read it twice'))
    assert ok(verb(arena, key, 'send_task_for_review', task_id=rid))['state'] == 'review'
    before = len(arena.get(f'/api/rooms/{rid}').json()['messages'])
    for name, more in (('complete_task', {'result': 'done'}), ('update_task', {'status': 'done'})):
        own = verb(arena, key, name, task_id=rid, **more)
        assert own.status_code == 409 and 'Somebody else approves' in own.json()['error']['message']
    assert len(arena.get(f'/api/rooms/{rid}').json()['messages']) == before
    assert arena.put(f'/api/rooms/{rid}/task', {'state': 'done'}).json()['state'] == 'done'


@pytest.mark.parametrize('code', [{'branch': 'fix/menu'}, {'worker_budget': {'tier': 2, 'steps': 8, 'tokens': 1024, 'seconds': 180}}])
def test_a_task_with_code_keeps_the_commit_rule(arena, code):
    rid, key = ready_to_hand_in(arena, **code)
    ok(verb(arena, key, 'update_task', task_id=rid, results='It works'))
    ok(verb(arena, key, 'report_gate', task_id=rid, passed=True, summary='12/12'))
    assert verb(arena, key, 'update_task', task_id=rid, status='gating').status_code == 409
    assert verb(arena, key, 'send_task_for_review', task_id=rid).status_code == 409
    ok(verb(arena, key, 'update_task', task_id=rid, commit='abc123'))
    assert ok(verb(arena, key, 'send_task_for_review', task_id=rid))['state'] == 'review'


def test_a_linked_coding_session_counts_as_code():
    from tq_arena.loom import transition_error
    card = {'state': 'building', 'results': 'It works'}
    assert transition_error(card, 'gating') is None
    assert 'commit' in transition_error(card | {'coding_session': True}, 'gating')
