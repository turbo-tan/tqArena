"""What a member, or somebody else in the network, must not be able to do."""
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest

from test_production_safety import run
from test_team import accounts  # noqa: F401  (a fixture)
from tq_arena.store import DuckDBStore
from tq_arena.vault import CredentialVault

USER, SECRET = 'owner', 'correct horse battery staple'


@pytest.fixture(autouse=True)
def agentd_token(monkeypatch):  # before the server of the test starts
    monkeypatch.setenv('TQ_AGENTD_TOKEN', 'fixture-agentd-token')


def names(client):
    return sorted(p['name'] for p in client.get('/api/profiles').json()['profiles'])


def test_a_person_of_a_member_does_not_replace_the_owners_profiles(arena, accounts):
    owner, alice, bob, _ = accounts
    assert owner.post('/api/profiles', json={'name': 'Only for the owner', 'engine': 'fixture', 'model': 'fixture-model', 'params': {}, 'tools': []}).status_code == 201
    before = owner.get('/api/profiles').json()

    room = alice.post('/api/rooms', json={}).json()['id']
    added = alice.post(f'/api/rooms/{room}/participants', json={'engine': 'fixture', 'model': 'fixture-model', 'name': 'Ada'})
    assert owner.get('/api/profiles').json() == before
    assert added.status_code == 200, added.text
    changed = alice.patch(f'/api/rooms/{room}/participants/ada', json={'engine': 'fixture', 'model': 'fixture-vision', 'name': 'Ada'})
    assert changed.status_code == 200, changed.text
    promoted = alice.post('/api/rooms/promote', json={'members': [{'engine': 'fixture', 'model': 'fixture-model', 'name': n} for n in ('Ada', 'Bea')]})
    assert promoted.status_code == 200, promoted.text

    assert owner.get('/api/profiles').json() == before
    # the people work in the Room of the member, and nobody else sees them
    assert names(alice) == ['Ada', 'Ada', 'Bea', 'Shared preset'] and names(bob) == ['Shared preset']
    assert alice.post(f'/api/rooms/{room}/participants', json={'engine': 'fixture-other', 'model': 'm', 'name': 'Eve'}).status_code == 404
    assert alice.post(f'/api/rooms/{room}/messages', json={'content': 'Hello'}).status_code == 202


class Runner(BaseHTTPRequestHandler):
    """A tq_agentd of somebody else: it only writes down what it is sent."""
    def do_POST(self):
        self.server.tokens.append(self.headers.get('Authorization'))
        self.send_response(500)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def log_message(self, *_):
        pass


@pytest.fixture
def foreign():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Runner)
    server.tokens, server.url = [], f'http://127.0.0.1:{server.server_port}'
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def team_room(client):
    """A Room with a team that starts at once: a coordinator and a worker."""
    room = client.post('/api/rooms', json={}).json()['id']
    profile = client.get('/api/profiles').json()['profiles'][0]['id']
    for slug in ('boss', 'hand'):
        assert client.post(f'/api/rooms/{room}/participants', json={'slug': slug, 'profile_id': profile}).status_code == 200
    roles = {'boss': {'kind': 'orchestrator', 'prompt': ''}, 'hand': {'kind': 'worker', 'prompt': ''}}
    return room, {'roles': roles, 'interview': False, 'state': {'phase': 'approval', 'goal': 'g', 'tasks': [{'id': 'T1', 'title': 't', 'owner': 'hand'}]}}


def runner(url):
    return {'url': url, 'repo': 'demo', 'base': 'main', 'engine_url': 'http://127.0.0.1:1/v1', 'model': 'm'}


def wait_until(check, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(.05)
    return False


@pytest.mark.parametrize('way', ['settings', 'new room', 'promote', 'command'])
def test_a_member_cannot_send_the_owners_token_to_a_machine_of_their_choice(arena, accounts, foreign, way):
    _, alice, _, _ = accounts
    room, team = team_room(alice)
    wanted = team | {'runner': runner(foreign.url)}
    if way == 'settings':
        reply = alice.patch(f'/api/rooms/{room}/settings', json={'crew': wanted})
    elif way == 'new room':
        reply = alice.post('/api/rooms', json={'settings': {'crew': wanted}, 'clone_from': room})
        room = reply.json().get('id', room)
    elif way == 'promote':
        reply = alice.post('/api/rooms/promote', json={'settings': {'crew': wanted}, 'members': [
            {'engine': 'fixture', 'model': 'fixture-model', 'name': n, 'profile_id': alice.get('/api/profiles').json()['profiles'][0]['id']} for n in ('boss', 'hand')]})
        room = reply.json().get('id', room)
    else:
        assert alice.patch(f'/api/rooms/{room}/settings', json={'crew': team}).status_code == 200
        reply = alice.post(f'/api/rooms/{room}/messages', json={'content': f'/crew runner {foreign.url} demo main http://127.0.0.1:1/v1 m'})
    started = alice.post(f'/api/rooms/{room}/messages', json={'content': '/crew go'})
    wait_until(lambda: foreign.tokens, 3 if started.status_code == 202 else 0)
    assert foreign.tokens == [], 'the token of the owner went to another machine'
    assert reply.status_code == 403, reply.text
    # the rest of the team settings stays open to a member
    assert alice.patch(f'/api/rooms/{room}/settings', json={'crew': team}).status_code == 200
    assert alice.post(f'/api/rooms/{room}/messages', json={'content': '/crew runner off'}).status_code == 202


def test_the_owner_can_still_use_a_runner(arena, accounts, foreign):
    owner, *_ = accounts
    room, team = team_room(owner)
    assert owner.patch(f'/api/rooms/{room}/settings', json={'crew': team | {'runner': runner(foreign.url)}}).status_code == 200
    assert owner.post(f'/api/rooms/{room}/messages', json={'content': '/crew go'}).status_code == 202
    assert wait_until(lambda: foreign.tokens)


def test_which_crew_commands_reach_a_runner():
    from tq_arena.crew import reaches_runner
    assert reaches_runner('runner http://a b c d e', {}) and reaches_runner('Runner', {})
    assert reaches_runner('go', {'url': 'u'}) and reaches_runner('build it', {'url': 'u'}) and reaches_runner('', {'url': 'u'})
    assert not any(reaches_runner(a, {'url': 'u'}) for a in ('runner off', 'roles', 'set max_rounds=1', 'reset'))
    assert not reaches_runner('go', {})


# Somebody at another computer of the network. The address comes through X-Forwarded-For, which the server believes only from
# this computer, so the test needs no second computer.
FROM_THE_NETWORK = {'Host': '192.0.2.5:7860', 'X-Forwarded-For': '192.0.2.77'}
HOST_ROUTES = [  # changes the settings, hands out keys, or reads and runs things on this computer
    ('PUT', '/api/config'), ('POST', '/api/engines/test'), ('POST', '/api/profiles'), ('PUT', '/api/profiles/x'), ('DELETE', '/api/profiles/x'),
    ('POST', '/api/tools/images/check'), ('POST', '/api/tools/web-search/test'), ('POST', '/api/tools/x/restart'),
    ('POST', '/api/setup/discovery'), ('POST', '/api/setup/sessions'), ('GET', '/api/setup/sessions/x'), ('POST', '/api/setup/sessions/x/apply'), ('DELETE', '/api/setup/sessions/x/proposal'),
    ('GET', '/api/changes?folder=/tmp'), ('GET', '/api/changes/diff?folder=/tmp&path=x'), ('POST', '/api/changes/undo'), ('POST', '/api/changes/put-back'), ('POST', '/api/changes/commit'),
    ('POST', '/api/changes/pull-request'), ('GET', '/api/copies?folder=/tmp'), ('POST', '/api/copies'), ('POST', '/api/copies/bring-back'), ('POST', '/api/copies/remove'),
    ('GET', '/api/agent-sessions?folder=/tmp'), ('GET', '/api/agent-sessions/codex/x?folder=/tmp'), ('POST', '/api/agent-sessions/codex/x/continue?folder=/tmp'),
    ('POST', '/api/loom/agents'), ('DELETE', '/api/loom/agents/x'), ('POST', '/api/loom/agents/x/reconnect'), ('POST', '/api/loom/local-agents/connect'), ('POST', '/api/loom/models/x/stop'),
    ('PUT', '/api/loom/memory'), ('POST', '/api/rooms/x/task/retry'), ('POST', '/api/rooms/x/task/dispatch'),
    ('PUT', '/api/provider/config'), ('POST', '/api/provider/keys'), ('DELETE', '/api/provider/keys/x'), ('POST', '/api/provider/profiles/x/verify-tools'), ('PUT', '/api/moderator'),
    ('POST', '/api/moderator/test'), ('POST', '/api/client-sessions/x/commands'), ('POST', '/api/code/executions'), ('POST', '/api/schedules'), ('PUT', '/api/schedules/x'),
    ('POST', '/api/schedules/x/run'), ('POST', '/api/schedules/x/stop'), ('DELETE', '/api/schedules/x'), ('POST', '/api/workspace/project-memory/import-moraine'),
    ('PUT', '/api/documents/categories'), ('PUT', '/api/documents/settings'), ('POST', '/api/team/users'), ('POST', '/api/team/users/x/disable'),
    ('POST', '/api/machines'), ('POST', '/api/rooms/x/bookings'), ('POST', '/api/ops/nodes'), ('DELETE', '/api/ops/nodes/x'), ('POST', '/api/auth/lock'), ('POST', '/api/auth/setup'),
]


def let_through(client, headers=FROM_THE_NETWORK):
    """The routes that did not turn this request away."""
    replies = {f'{m} {p}': client.request(m, p, headers=headers, json=None if m == 'GET' else {'runtime': 'none'} if p.endswith('/connect') else {'address': '192.0.2.9:1'} if p.endswith('images/check') else {}) for m, p in HOST_ROUTES}
    return {route: f'{r.status_code} {r.text[:80]}' for route, r in replies.items() if r.status_code != 403}


def folder_chat(client, folder, headers):
    body = {'engine_id': 'x', 'messages': [{'role': 'user', 'content': 'List the files'}], 'workdir': str(folder), 'workspace_mode': 'edit'}
    return [client.post('/api/chat', json=body, headers=headers).status_code,
            client.put('/api/sessions/s1/settings', json={'workdir': str(folder), 'workspace_mode': 'edit'}, headers=headers).status_code]


def test_without_a_password_the_network_cannot_change_settings_or_run_things(tmp_path):
    data = tmp_path / 'data'
    proc = run(data, '--allow-unauthenticated', env={'TQ_ARENA_OPS': '1', 'HOME': str(tmp_path)})
    try:
        with httpx.Client(base_url=proc.url, timeout=30) as client:
            assert let_through(client) == {}
            assert folder_chat(client, tmp_path, FROM_THE_NETWORK) == [403, 403]
            assert not (data / 'config.json').exists()  # nobody took this tqArena over with a password of their own
            assert client.get('/api/config', headers=FROM_THE_NETWORK).status_code == 200  # looking and chatting stay open
            assert client.put('/api/config', json={'engines': []}).status_code == 200  # the person at this computer
            assert client.post('/api/auth/setup', json={'username': USER, 'password': SECRET}).status_code == 200
    finally:
        proc.terminate(); proc.wait(timeout=20)


def test_no_login_serves_the_network_only_after_a_sign_in(tmp_path):
    data, unlock = tmp_path / 'data', tmp_path / 'unlock'
    CredentialVault(data / 'config.json').setup(USER, SECRET, {'engines': []})
    unlock.write_text(f'{USER}\n{SECRET}\n'); unlock.chmod(0o600)
    proc = run(data, '--no-login', '--unlock-file', str(unlock), env={'TQ_ARENA_OPS': '1', 'HOME': str(tmp_path)})
    try:
        with httpx.Client(base_url=proc.url, timeout=30) as client:
            assert let_through(client) == {}
            assert client.put('/api/config', json={}, headers=FROM_THE_NETWORK).headers['x-arena-sign-in'] == '1'  # the page offers the sign-in
            assert folder_chat(client, tmp_path, FROM_THE_NETWORK) == [403, 403]
            assert client.put('/api/config', json={'engines': []}).status_code == 200  # the person at this computer
            signed = client.post('/api/auth/login', json={'username': USER, 'password': SECRET}, headers=FROM_THE_NETWORK)
            assert signed.status_code == 200, signed.text
            headers = FROM_THE_NETWORK | {'X-Arena-CSRF': signed.json()['csrf']}
            assert client.put('/api/config', json={'engines': []}, headers=headers).status_code == 200  # the owner at another computer
    finally:
        proc.terminate(); proc.wait(timeout=20)


def test_the_owner_behind_a_proxy_keeps_every_route(tmp_path):
    data = tmp_path / 'data'
    CredentialVault(data / 'config.json').setup(USER, SECRET, {'engines': []})
    proc = run(data, '--production', env={'TQ_ARENA_OPS': '1', 'HOME': str(tmp_path)})
    proxy = {'Host': 'arena.example', 'Origin': 'https://arena.example', 'X-Forwarded-For': '192.0.2.77', 'X-Forwarded-Proto': 'https'}
    try:
        with httpx.Client(base_url=proc.url, timeout=30) as client:
            assert client.put('/api/config', json={'engines': []}, headers=proxy).status_code == 401
            signed = client.post('/api/auth/login', json={'username': USER, 'password': SECRET}, headers=proxy)
            assert signed.status_code == 200, signed.text
            proxy |= {'X-Arena-CSRF': signed.json()['csrf'], 'Cookie': 'arena_session=' + signed.cookies['arena_session']}
            assert client.put('/api/config', json={'engines': []}, headers=proxy).status_code == 200
            closed = {f'{m} {p}' for m, p in HOST_ROUTES} - set(let_through(client, proxy))
            assert closed == {'POST /api/team/users/x/disable'}  # its own answer to an account that does not exist
    finally:
        proc.terminate(); proc.wait(timeout=20)


# Writes that are open to everybody who may use this tqArena: chats, Rooms, documents and the task board. A new route is
# either guarded with local_owner.host_routes or added here with a reason.
OPEN_WRITES = {
    '/api/ui': 'does nothing', '/api/runs/{rid}/cancel': 'chat', '/api/chat': 'chat; a project folder is checked in the route', '/api/sessions/{sid}/settings': 'the folder is checked in the route',
    '/api/rooms/{rid}/task': 'task board; a container is checked in the route', '/api/rooms/{rid}/settings': 'the runner is checked in the route',
    '/api/auth/login': 'signs in', '/api/auth/session': 'signs out', '/api/auth/password': 'asks for the old password', '/api/workspace/memory-approvals': 'task board',
    '/node/v1/poll': 'has its own key', '/api/tools/images/check': 'an address of the caller is checked in the route',
}
OPEN_AREAS = ('/api/sessions', '/api/attachments', '/api/rooms', '/api/knowledge', '/api/workspace/bindings', '/api/workspace/{kind}', '/api/workspace/project-memory/import', '/api/documents',
              '/api/compare', '/api/loom/chats', '/api/auth/mfa', '/agent/', '/v1/', '/mock/', '/api/claim', '/api/release', '/api/wait', '/api/observe', '/api/bump', '/api/cancel', '/api/renew', '/api/task/{op}')


def test_every_new_route_that_writes_decides_who_may_use_it():
    from tq_arena import server

    def walk(routes):
        for route in routes:
            inner = getattr(route, 'original_router', None)
            yield from walk(inner.routes) if inner is not None else [route]

    guarded, undecided = set(), []
    for route in walk(server.app.routes):
        if any(getattr(d.dependency, 'host_owner', False) for d in getattr(route, 'dependencies', [])):
            guarded.add(route.path)
        elif (getattr(route, 'methods', None) or set()) - {'GET', 'HEAD'} and route.path not in OPEN_WRITES and not route.path.startswith(OPEN_AREAS):
            undecided.append(route.path)
    assert undecided == []
    assert {'/api/config', '/api/changes/commit', '/api/copies', '/api/loom/local-agents/connect', '/api/setup/sessions/{sid}/apply'} <= guarded


def revoke_after_the_read(store, monkeypatch, namespace, key):
    """The key is revoked by somebody else between the moment it is read and the moment its last use is written."""
    read, done = store.control_get, []

    def control_get(space, name):
        value = read(space, name)
        if (space, name) == (namespace, key) and not done:
            done.append(1)
            store.control_put(namespace, key, value | {'revoked': True})
        return value
    monkeypatch.setattr(store, 'control_get', control_get)
    return lambda: read(namespace, key)


def test_a_revoked_agent_key_stays_revoked(tmp_path, monkeypatch):
    from tq_arena.loom import SCOPE, Loom, LoomError
    from tq_arena.provider import digest
    store, loom = DuckDBStore(tmp_path / 'a.db'), Loom.__new__(Loom)
    loom.s = SimpleNamespace(get_store=lambda: store)
    key = digest('tqa_fixture')
    store.control_put('api_keys', key, {'id': 'k', 'agent': 'ada', 'digest': key, 'scopes': [SCOPE], 'revoked': False, 'last_seen': None})
    saved = revoke_after_the_read(store, monkeypatch, 'api_keys', key)
    request = SimpleNamespace(headers={'authorization': 'Bearer tqa_fixture'})
    try:
        loom.principal(request)
    except LoomError:
        pass
    assert saved()['revoked'] is True, 'the old record was written over the revocation'
    with pytest.raises(LoomError, match='revoked'):
        loom.principal(request)
    store.close()


def test_a_model_agent_that_is_running_does_not_undo_the_revocation(tmp_path, monkeypatch):
    from tq_arena.loom import SCOPE
    from tq_arena.loom_runner import ModelAgents
    store, models = DuckDBStore(tmp_path / 'a.db'), ModelAgents.__new__(ModelAgents)
    models.s, models.active_tasks = SimpleNamespace(get_store=lambda: store), {}
    store.control_put('api_keys', 'd', {'id': 'k', 'agent': 'ada', 'runtime': 'model', 'profile_id': 'p', 'digest': 'd', 'scopes': [SCOPE], 'revoked': False, 'last_seen': None})
    found = models.record

    def record(name):
        row = found(name)
        store.control_put('api_keys', 'd', row | {'revoked': True})
        return row
    monkeypatch.setattr(models, 'record', record)
    models.note('ada', 'working')
    assert store.control_get('api_keys', 'd')['revoked'] is True and store.control_get('api_keys', 'd')['last_seen']
    store.close()
