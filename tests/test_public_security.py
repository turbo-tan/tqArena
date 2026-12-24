"""What a member, or somebody else in the network, must not be able to do."""
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from test_team import PASSWORD, accounts, login  # noqa: F401  (accounts is a fixture)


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
