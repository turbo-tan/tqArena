"""The + menu of a Room: one choice of tools for all its models, kept with the Room."""
import json

import httpx
import pytest

from test_agora import wait_room
from test_room_agents_e2e import call
from test_team import accounts, login  # noqa: F401  (fixture)


def person(client, rid, slug, engine='fixture', tools=()):
    profile = client.post('/api/profiles', {'engine': engine, 'model': 'fixture-model', 'name': slug, 'tools': list(tools), 'params': {}}).json()
    added = client.post(f'/api/rooms/{rid}/participants', {'slug': slug, 'profile_id': profile['id'], 'budget': {'cooldown': 0}})
    assert added.status_code == 200, added.text


def room(arena, *people, speakers=1):
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0, 'speakers': speakers}}).json()['id']
    for one in people:
        person(arena, rid, *one) if isinstance(one, tuple) else person(arena, rid, one)
    return rid


def switch(arena, rid, tool, on):
    return httpx.patch(f'{arena.url}/api/rooms/{rid}/tools', json={'tool': tool, 'on': on}, timeout=10)


def ask(arena, rid, text):
    before = len(arena.engine.requests)
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': text}).status_code == 202
    return wait_room(arena, rid)['messages'], [r['body'] for r in arena.engine.requests[before:]]


def names(body):
    return {t['function']['name'] for t in body.get('tools', [])}


def with_engines(arena, **bases):
    """More connections beside the usual one: {id: path of the fixture server}."""
    file = arena.data / 'config.json'
    config = json.loads(file.read_text())
    for name, path in bases.items():
        config['engines'].append({**config['engines'][0], 'id': name, 'name': name, 'base_url': arena.engine.url.replace('/v1', path), 'capabilities': {}})
    file.write_text(json.dumps(config))
    arena.restart()


def test_a_new_room_searches_the_web_and_the_choice_stays(arena):
    rid = room(arena, 'ada', 'ben', speakers=2)
    assert arena.get(f'/api/rooms/{rid}').json()['tools'] == ['web_search']
    messages, sent = ask(arena, rid, '@all TOOL what is new?')
    answers = [m for m in messages if m['author'] in ('ada', 'ben')]
    assert len(answers) == 2 and all(m['status'] == 'completed' for m in answers)
    for answer in answers:
        call, = answer['metrics']['tool_calls']
        assert call['name'] == 'web_search' and 'https://example.com/0' in call['result']
    assert all(names(body) == {'web_search'} for body in sent)
    assert switch(arena, rid, 'web_extract', True).json() == {'tools': ['web_search', 'web_extract']}
    assert switch(arena, rid, 'web_search', False).json() == {'tools': ['web_extract']}
    arena.restart()
    assert arena.get(f'/api/rooms/{rid}').json()['tools'] == ['web_extract']
    switch(arena, rid, 'web_extract', False)
    _, sent = ask(arena, rid, '@ada hello')
    assert [names(body) for body in sent] == [set()]
    assert 'No tools are enabled' in sent[0]['messages'][0]['content']


def test_the_choice_belongs_to_one_room(arena):
    one, two = room(arena, 'ada'), room(arena, 'eve')
    assert switch(arena, one, 'web_extract', True).json() == {'tools': ['web_search', 'web_extract']}
    assert arena.get(f'/api/rooms/{two}').json()['tools'] == ['web_search']
    messages, sent = ask(arena, one, 'hello')
    assert names(sent[0]) == {'web_search', 'web_extract'}


def test_two_windows_do_not_undo_each_other(arena):
    from websockets.sync.client import connect
    rid = room(arena, 'ada')
    with connect(arena.url.replace('http', 'ws') + f'/api/rooms/{rid}/ws') as other:
        assert json.loads(other.recv(5))['room']['tools'] == ['web_search']
        switch(arena, rid, 'web_extract', True)
        assert json.loads(other.recv(5)) == {'type': 'tools', 'tools': ['web_search', 'web_extract']}
    # The second window still thinks that only Web search is on, and switches that off: the other choice stays.
    assert switch(arena, rid, 'web_search', False).json() == {'tools': ['web_extract']}


def test_what_a_person_has_already_keeps_working(arena):
    rid = room(arena, ('ada', 'fixture', ['todo', 'web_search']), 'ben', speakers=2)
    switch(arena, rid, 'web_search', False)
    _, sent = ask(arena, rid, '@all hello')
    assert sorted(map(sorted, map(names, sent))) == [[], ['todo', 'web_search']]


def test_off_in_add_ins_is_off_in_the_room(arena):
    rid = room(arena, 'ada')
    config = arena.get('/api/config').json()
    assert arena.put('/api/config', {**config, 'tools_off': ['web_search']}).status_code == 200
    refused = switch(arena, rid, 'web_search', True)
    assert refused.status_code == 422 and 'switched off in tqArena' in refused.json()['detail']
    messages, sent = ask(arena, rid, 'hello')
    assert names(sent[0]) == set() and messages[-1]['status'] == 'completed'
    assert arena.get(f'/api/rooms/{rid}').json()['tools'] == ['web_search']  # remembered for when it is back
    arena.put('/api/config', {**config, 'tools_off': []})
    assert names(ask(arena, rid, 'hello again')[1][0]) == {'web_search'}


@pytest.mark.parametrize('body', [{}, {'tool': 'web_search'}, {'tool': 'todo', 'on': True}, {'tool': 'ws_run', 'on': True},
                                  {'tool': 'mcp:unknown', 'on': True}, {'tool': ['web_search'], 'on': True}, {'tool': 'web_search', 'on': 1}])
def test_only_known_tools(arena, body):
    rid = room(arena)
    assert httpx.patch(f'{arena.url}/api/rooms/{rid}/tools', json=body).status_code == 422
    assert httpx.patch(f'{arena.url}/api/rooms/missing/tools', json={'tool': 'web_search', 'on': True}).status_code == 404


def test_models_without_tools_answer_as_before(arena):
    with_engines(arena, plain='/text-only/v1', strict='/no-tools/v1')
    rid = room(arena, ('ada', 'fixture'), ('ben', 'plain'), ('cid', 'strict'))
    asked = arena.get(f'/api/rooms/{rid}/tools').json()['people']
    assert {p['slug']: p['tools'] for p in asked} == {'ada': True, 'ben': False, 'cid': True}
    messages, sent = ask(arena, rid, '@ben hello')
    assert messages[-1]['status'] == 'completed' and [names(b) for b in sent] == [set()]
    # This server says so only when it gets tools: asked again without them, and remembered.
    messages, sent = ask(arena, rid, '@cid hello')
    assert messages[-1]['status'] == 'completed' and messages[-1]['error'] is None, messages[-1]
    assert [names(b) for b in sent] == [{'web_search'}, set()]
    assert 'No tools are enabled' in sent[1]['messages'][0]['content'] and 'Available tools' not in sent[1]['messages'][0]['content']
    assert {p['slug']: p['tools'] for p in arena.get(f'/api/rooms/{rid}/tools').json()['people']} == {'ada': True, 'ben': False, 'cid': False}
    assert [names(b) for b in ask(arena, rid, '@cid and now?')[1]] == [set()]


def test_a_model_that_got_no_tools_cannot_run_one(arena):
    """The fixture model calls web_search even when the question came without any tools."""
    with_engines(arena, strict='/no-tools/v1')
    rid = room(arena, ('cid', 'strict'))
    messages, sent = ask(arena, rid, 'TOOL what is new?')
    assert [names(b) for b in sent] == [{'web_search'}, set()]
    assert messages[-1]['metrics']['tool_calls'] == [] and 'not offered' in messages[-1]['error']


def test_a_person_who_asked_for_tools_still_hears_why_not(arena):
    with_engines(arena, strict='/no-tools/v1')
    rid = room(arena, ('cid', 'strict', ['web_search']))
    messages, sent = ask(arena, rid, 'hello')
    assert messages[-1]['status'] == 'failed' and 'does not support tools' in messages[-1]['error'] and len(sent) == 1


def test_other_errors_are_not_hidden(arena):
    rid = room(arena, 'ada')
    messages, sent = ask(arena, rid, 'HTTP_ERROR')
    assert messages[-1]['status'] == 'failed' and len(sent) == 1


def test_draft_and_improve_uses_the_tools_of_the_room(arena):
    rid = room(arena, 'ada', 'ben')
    before = len(arena.engine.model_requests)
    messages, sent = ask(arena, rid, '/loop hello')
    drafts = [b for b in sent if names(b)]
    assert len(arena.engine.model_requests) - before == len(drafts)  # what a model can do is asked once for each draft
    assert len(drafts) >= 2 and all(names(b) == {'web_search'} and 'Available tools: web_search' in b['messages'][0]['content'] for b in drafts)


def test_threads_of_tasks_and_deleted_rooms(arena):
    key = arena.post('/api/loom/agents', {'name': 'helper', 'runtime': 'rest', 'rooms': '*'}).json()['key']
    task = call(arena, key, 'create_task', title='A task', goal='Do it', idempotency_key='t')
    assert arena.get(f"/api/rooms/{task['id']}").json()['tools'] == []
    # The page makes a Room first and then its card.
    mine = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    assert arena.put(f'/api/rooms/{mine}/task', {'title': 'A task', 'goal': 'Do it'}).status_code == 200
    assert arena.get(f'/api/rooms/{mine}').json()['tools'] == []
    # A Room with models that gets a card keeps what was chosen there.
    talk = room(arena, 'eve')
    assert arena.put(f'/api/rooms/{talk}/task', {'title': 'A task', 'goal': 'Do it'}).status_code == 200
    assert arena.get(f'/api/rooms/{talk}').json()['tools'] == ['web_search']
    rid = room(arena, 'ada')
    assert httpx.delete(f'{arena.url}/api/rooms/{rid}').status_code == 200
    assert arena.get(f'/api/rooms/{rid}/tools').status_code == 404


def test_coding_agents_get_none_of_our_tools(arena):
    key = arena.post('/api/loom/agents', {'name': 'helper', 'runtime': 'rest', 'rooms': '*'}).json()['key']
    rid = room(arena, 'ada')
    assert arena.put(f'/api/rooms/{rid}/agents/helper', {}).status_code == 200
    _, sent = ask(arena, rid, '@helper look this up')
    assert sent == []
    assert 'web_search' not in json.dumps(call(arena, key, 'get_inbox'))
    assert [p['slug'] for p in arena.get(f'/api/rooms/{rid}/tools').json()['people']] == ['ada']


def test_other_accounts_keep_their_limits(arena, accounts, engine):  # noqa: F811
    owner, alice, bob, users = accounts
    made = owner.post('/api/team/users', json={'username': 'carol', 'password': 'fixture-member-password-long', 'engine_ids': ['fixture'],
                                               'profile_ids': [], 'tool_ids': ['web_search'], 'max_tokens': 64})
    assert made.status_code == 201, made.text
    plain = alice.post('/api/rooms', json={}).json()
    assert alice.get('/api/rooms/' + plain['id']).json()['tools'] == []
    refused = alice.patch(f"/api/rooms/{plain['id']}/tools", json={'tool': 'web_search', 'on': True})
    assert refused.status_code == 403
    assert bob.patch(f"/api/rooms/{plain['id']}/tools", json={'tool': 'web_search', 'on': False}).status_code == 404
    login(bob, 'carol')
    rid = bob.post('/api/rooms', json={}).json()['id']
    assert bob.get(f'/api/rooms/{rid}').json()['tools'] == ['web_search']
    assert bob.patch(f'/api/rooms/{rid}/tools', json={'tool': 'web_extract', 'on': True}).status_code == 403


def test_a_tool_server_that_was_removed_is_not_chosen_when_it_comes_back(arena):
    rid = room(arena, 'ada')
    config = arena.get('/api/config').json()
    server = {'id': 'notes', 'name': 'Notes', 'transport': 'http', 'url': 'http://127.0.0.1:9/mcp', 'headers': {}, 'enabled': True}
    assert arena.put('/api/config', {**config, 'mcp_servers': [server]}).status_code == 200
    assert switch(arena, rid, 'mcp:notes', True).json() == {'tools': ['web_search', 'mcp:notes']}
    arena.put('/api/config', {**config, 'mcp_servers': []})
    arena.put('/api/config', {**config, 'mcp_servers': [server]})
    assert arena.get(f'/api/rooms/{rid}').json()['tools'] == ['web_search']


def test_a_slow_model_server_does_not_change_who_comes_first(arena):
    with_engines(arena, slow='/slow-list/v1')
    rid = room(arena, ('ada', 'slow'), 'ben', speakers=2)
    messages, sent = ask(arena, rid, '@ada @ben hello')
    assert [m['author'] for m in messages] == ['human', 'ada', 'ben'] and all(names(b) == {'web_search'} for b in sent)


def test_a_crew_answers_in_the_order_of_the_room(arena):
    with_engines(arena, slow='/slow-list/v1')
    rid = room(arena, 'boss', ('ada', 'slow'), 'ben', ('eve', 'slow'), 'fay')
    roles = {'boss': 'orchestrator', 'ada': 'worker', 'ben': 'worker', 'eve': 'explorer', 'fay': 'explorer'}
    tasks = [{'id': 'T1', 'title': 'One', 'owner': 'ada'}, {'id': 'T2', 'title': 'Two', 'owner': 'ben'}]

    def spoke(command, **state):
        crew = {'roles': {slug: {'kind': kind, 'prompt': ''} for slug, kind in roles.items()}, 'interview': False, 'state': state}
        changed = httpx.patch(f'{arena.url}/api/rooms/{rid}/settings', json={'crew': crew}, timeout=10)
        assert changed.status_code == 200, changed.text
        before = len(arena.get(f'/api/rooms/{rid}').json()['messages'])
        return [m['author'] for m in ask(arena, rid, command)[0][before:] if m['author'] in roles]
    assert spoke('/crew now Write a poem') == ['eve', 'fay', 'boss']
    assert spoke('/crew go', phase='approval', goal='Write a poem', tasks=tasks) == ['ada', 'ben', 'boss']
