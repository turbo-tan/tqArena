"""Server side of the settings of one chat (tools, project folder) and of what tqArena offers at all."""
import json
import os
from pathlib import Path
import sys
import time

import httpx

from test_team import PASSWORD, accounts, login  # noqa: F401 (accounts is a fixture)

FIXTURE = str(Path(__file__).with_name('mcp_fixture.py'))
NOTHING = {'tools': {}, 'workdir': '', 'workspace_mode': 'off'}


def ask(client, sid='one-chat', text='Hello', **more):
    body = {'engine_id': 'fixture', 'model': 'fixture-model', 'session_id': sid, 'pane_id': 'pane-1', 'params': {},
            'messages': [{'role': 'user', 'content': text}], **more}
    return client.post('/api/chat', json=body) if isinstance(client, httpx.Client) else client.post('/api/chat', body)


def offered(engine):
    return {t['function']['name'] for t in engine.requests[-1]['body'].get('tools', [])}


def kept(client, sid='one-chat'):
    response = client.get(f'/api/sessions/{sid}/settings')
    assert response.status_code == 200, response.text
    return response.json()


def test_settings_are_kept_with_the_chat_and_gone_with_it(arena, tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    path = '/api/sessions/one-chat/settings'
    assert kept(arena) == NOTHING
    # The parts are saved one by one, so a page that is behind can not switch something else on again.
    assert arena.put(path, {'tools': {'pane-1': ['web_search', 'todo', 'no-such-tool', 'mcp:none']}}).status_code == 200
    assert arena.put(path, {'workdir': str(repo), 'workspace_mode': 'edit'}).status_code == 200
    assert arena.put(path, {'tools': {'pane-2': []}}).status_code == 200
    expected = {'tools': {'pane-1': ['web_search', 'todo'], 'pane-2': []}, 'workdir': str(repo), 'workspace_mode': 'edit'}
    assert kept(arena) == expected
    assert ask(arena).status_code == 200
    arena.restart()
    assert arena.get('/api/sessions/one-chat').json()['settings'] == expected
    assert kept(arena, 'other-chat') == NOTHING
    assert httpx.delete(arena.url + '/api/sessions/one-chat').status_code == 200
    assert kept(arena) == NOTHING


def test_bad_settings_are_refused(arena, tmp_path):
    path = '/api/sessions/one-chat/settings'
    for body in ([], {'tools': []}, {'tools': {'p': 'web_search'}}, {'tools': {'p': [1]}}, {'tools': {'x' * 200: []}}, {'other': 1},
                 {'workdir': '/etc', 'workspace_mode': 'readonly'}, {'workdir': str(tmp_path / 'nope'), 'workspace_mode': 'edit'},
                 {'workdir': '', 'workspace_mode': 'edit'}, {'workdir': str(tmp_path)}, {'workspace_mode': 'edit'},
                 {'workdir': str(tmp_path), 'workspace_mode': 'everything'}):
        assert arena.put(path, body).status_code == 422, body
    assert arena.put('/api/sessions/bad%20id/settings', {'tools': {}}).status_code == 422
    assert kept(arena) == NOTHING


def test_a_page_that_is_behind_can_not_use_a_folder_that_was_changed(arena, engine, tmp_path):
    repo, other = tmp_path / 'repo', tmp_path / 'other'
    repo.mkdir()
    other.mkdir()
    path, folder = '/api/sessions/one-chat/settings', {'workdir': str(repo), 'workspace_mode': 'edit'}
    assert arena.put(path, folder).status_code == 200
    assert ask(arena, **folder).status_code == 200
    assert 'ws_run' in offered(engine)
    sent = len(engine.requests)
    for now in ({**folder, 'workspace_mode': 'off'}, {**folder, 'workspace_mode': 'readonly'}, {**folder, 'workdir': str(other)}):
        assert arena.put(path, now).status_code == 200
        refused = ask(arena, **folder)
        assert refused.status_code == 409 and 'changed' in refused.json()['detail']
    assert len(engine.requests) == sent


def test_copies_of_a_chat_do_not_carry_its_settings(arena, engine, tmp_path):
    repo = tmp_path / 'private_repo'
    repo.mkdir()
    assert arena.put('/api/sessions/one-chat/settings', {'tools': {'pane-1': ['todo']}, 'workdir': str(repo), 'workspace_mode': 'edit'}).status_code == 200
    assert ask(arena).status_code == 200
    fork = arena.post('/api/sessions/one-chat/fork', {'pane_id': 'pane-1'}).json()['id']
    assert kept(arena, fork) == NOTHING
    export = arena.get('/api/sessions/one-chat/export')
    assert 'private_repo' not in export.text and 'settings' not in export.json()['session']
    # A file made by somebody else does not switch anything on either.
    data = export.json()
    data['session']['settings'] = {'tools': {'pane-1': ['todo']}, 'workdir': str(repo), 'workspace_mode': 'edit'}
    data['session']['panes'][0].update(tools=['todo'], workdir=str(repo), workspace_mode='edit')
    copy = arena.post('/api/sessions/import', data)
    assert copy.status_code == 200, copy.text
    assert kept(arena, copy.json()['id']) == NOTHING
    room = arena.post('/api/rooms', {'session_id': 'one-chat'})
    assert room.status_code == 201 and 'private_repo' not in room.text


def test_accounts_have_their_own_settings_and_no_folder(arena, accounts, engine, tmp_path):  # noqa: F811
    owner, alice, bob, users = accounts
    repo = tmp_path / 'repo'
    repo.mkdir()
    path, folder = '/api/sessions/same-id/settings', {'workdir': str(repo), 'workspace_mode': 'readonly'}
    assert owner.put(path, json={'tools': {'pane-1': ['todo']}, **folder}).status_code == 200
    assert kept(alice, 'same-id') == NOTHING
    assert alice.put(path, json=folder).status_code == 403
    assert alice.put(path, json={'tools': {'pane-1': ['web_search']}}).status_code == 403  # not given to this account
    assert alice.put(path, json={'tools': {'pane-1': []}}).status_code == 200
    assert ask(alice, 'same-id', **folder).status_code == 403
    assert kept(bob, 'same-id') == NOTHING
    assert kept(owner, 'same-id') == {'tools': {'pane-1': ['todo']}, **folder}
    assert engine.requests == []


def test_the_owner_chooses_what_tqarena_offers(arena, accounts, engine, tmp_path):  # noqa: F811
    owner, _, _, _ = accounts
    made = owner.post('/api/team/users', json={'username': 'carol', 'password': PASSWORD, 'engine_ids': ['fixture'],
                                               'profile_ids': [], 'tool_ids': ['web_search'], 'max_tokens': 64})
    assert made.status_code == 201
    config = owner.get('/api/config').json()
    with httpx.Client(base_url=arena.url, timeout=30) as carol:
        login(carol, 'carol')
        assert ask(carol, tools=['web_search']).status_code == 200
        assert owner.put('/api/config', json={**config, 'tools_off': ['web_search']}).status_code == 200
        refused = ask(carol, tools=['web_search'])
        assert refused.status_code == 422 and 'Web search is switched off' in refused.json()['detail']
        assert carol.get('/api/tools').json()['off'] == ['web_search']
        assert carol.put('/api/config', json=config).status_code == 403


def test_a_tool_that_is_off_is_refused_and_stays_off(arena, engine, tmp_path):
    config = arena.get('/api/config').json()
    server = {'id': 'echo', 'name': 'Echo tools', 'transport': 'stdio', 'command': os.environ.get('ARENA_TEST_PYTHON', sys.executable), 'args': [FIXTURE]}
    folder = {'workdir': str(tmp_path), 'workspace_mode': 'readonly'}
    off = ['web_search', 'web_extract', 'generate_image', 'todo', 'memory', 'folder']
    assert arena.get('/api/tools').json()['off'] == []  # nothing is off until the owner says so
    assert arena.put('/api/config', {**config, 'mcp_servers': [{**server, 'enabled': False}], 'tools_off': off}).status_code == 200
    # A caller that does not know the switches leaves them as they are.
    assert arena.put('/api/config', {key: value for key, value in arena.get('/api/config').json().items() if key != 'tools_off'}).status_code == 200
    arena.restart()
    assert arena.get('/api/config').json()['tools_off'] == off
    assert arena.get('/api/tools').json()['off'] == off + ['mcp:echo']
    for more, name in [({'tools': [tool]}, None) for tool in off[:-1]] + [({'tools': ['mcp:echo']}, 'Echo tools'), (folder, 'Project folder')]:
        refused = ask(arena, **more)
        assert refused.status_code == 422 and 'is switched off' in refused.json()['detail'], more
        assert name is None or refused.json()['detail'].startswith(name)
    assert arena.put('/api/sessions/one-chat/settings', folder).status_code == 422
    assert arena.put('/api/sessions/one-chat/settings', {**folder, 'workspace_mode': 'off'}).status_code == 200
    assert engine.requests == []
    assert ask(arena).status_code == 200
    for bad in ('web_search', ['no-such-tool'], [1]):
        assert arena.put('/api/config', {**config, 'tools_off': bad}).status_code == 422


def test_a_new_tool_server_does_not_inherit_the_chats_of_a_removed_one(arena):
    config = arena.get('/api/config').json()
    server = {'id': 'echo', 'transport': 'stdio', 'command': os.environ.get('ARENA_TEST_PYTHON', sys.executable), 'args': [FIXTURE], 'enabled': False}
    assert arena.put('/api/config', {**config, 'mcp_servers': [server]}).status_code == 200
    assert arena.put('/api/sessions/one-chat/settings', {'tools': {'pane-1': ['mcp:echo', 'todo']}}).status_code == 200
    # Off and on again keeps the choice of the chat; removing the server ends it.
    assert arena.put('/api/config', {**config, 'mcp_servers': [{**server, 'enabled': True}]}).status_code == 200
    assert kept(arena)['tools'] == {'pane-1': ['mcp:echo', 'todo']}
    assert arena.put('/api/config', {**config, 'mcp_servers': []}).status_code == 200
    assert arena.put('/api/config', {**config, 'mcp_servers': [server]}).status_code == 200
    assert kept(arena)['tools'] == {'pane-1': ['todo']}


def test_rooms_follow_the_global_switch(arena, engine):
    profile = arena.post('/api/profiles', {'name': 'Searcher', 'engine': 'fixture', 'model': 'fixture-model', 'params': {}, 'tools': ['web_search', 'todo']}).json()

    def answer(text):
        room = arena.post('/api/rooms', {}).json()['id']
        assert arena.post(f'/api/rooms/{room}/participants', {'slug': 'searcher', 'profile_id': profile['id']}).status_code < 300
        assert arena.post(f'/api/rooms/{room}/messages', {'content': text}).status_code < 300
        for _ in range(100):
            state = arena.get(f'/api/rooms/{room}').json()
            if not state['running'] and any(m['author'] == 'searcher' and m.get('status') == 'completed' for m in state['messages']):
                return offered(engine)
            time.sleep(.1)
        raise AssertionError(json.dumps(state))
    assert answer('First question') == {'web_search', 'todo'}
    config = arena.get('/api/config').json()
    assert arena.put('/api/config', {**config, 'tools_off': ['web_search']}).status_code == 200
    assert answer('Second question') == {'todo'}


def test_a_folder_is_used_only_when_it_is_saved_with_the_chat(arena, engine, tmp_path):
    folder = {'workdir': str(tmp_path), 'workspace_mode': 'edit'}
    # A page from before this rule still takes its folder along into the next chat.
    refused = ask(arena, 'never-chosen', **folder)
    assert refused.status_code == 409 and 'not switched on in this chat' in refused.json()['detail']
    assert ask(arena, 'never-chosen', workdir=str(tmp_path)).status_code == 409
    assert arena.put('/api/sessions/one-chat/settings', folder).status_code == 200
    assert ask(arena, **folder).status_code == 200 and 'ws_run' in offered(engine)
    sent = len(engine.requests)
    assert httpx.delete(arena.url + '/api/sessions/one-chat').status_code == 200
    assert ask(arena, **folder).status_code == 409
    assert len(engine.requests) == sent


def test_tools_must_be_a_list_of_names(arena, engine):
    config = arena.get('/api/config').json()
    assert arena.put('/api/config', {**config, 'tools_off': ['web_search']}).status_code == 200
    for tools in ('web_search', {'web_search': 1}, [1], [['web_search']], None):
        assert ask(arena, tools=tools).status_code == 422, tools
    assert engine.requests == []


def test_a_page_that_is_behind_can_not_use_a_tool_that_was_switched_off(arena, engine):
    path = '/api/sessions/one-chat/settings'
    assert ask(arena, 'api-chat', tools=['web_search']).status_code == 200  # a program names its tools with each message
    assert arena.put(path, {'tools': {'pane-1': ['todo']}}).status_code == 200
    assert ask(arena, tools=['todo', 'documents']).status_code == 200
    assert ask(arena).status_code == 200
    sent = len(engine.requests)
    refused = ask(arena, tools=['todo', 'web_search'])
    assert refused.status_code == 409 and 'changed' in refused.json()['detail']
    assert ask(arena, tools=['generate_image']).status_code == 409
    assert len(engine.requests) == sent
    assert ask(arena, tools=['generate_image'], picture=True).status_code == 200  # a picture asked for in this message
    assert ask(arena, tools=['web_search'], picture=True).status_code == 409


def test_a_removed_tool_server_is_forgotten_by_every_account(arena, accounts):  # noqa: F811
    owner, _, _, _ = accounts
    config = owner.get('/api/config').json()
    server = {'id': 'echo', 'transport': 'stdio', 'command': os.environ.get('ARENA_TEST_PYTHON', sys.executable), 'args': [FIXTURE], 'enabled': False}
    assert owner.put('/api/config', json={**config, 'mcp_servers': [server]}).status_code == 200
    made = owner.post('/api/team/users', json={'username': 'carol', 'password': PASSWORD, 'engine_ids': ['fixture'],
                                               'profile_ids': [], 'tool_ids': ['mcp:echo', 'web_search'], 'max_tokens': 64})
    assert made.status_code == 201
    tools = {'tools': {'pane-1': ['mcp:echo', 'web_search']}}
    with httpx.Client(base_url=arena.url, timeout=30) as carol:
        login(carol, 'carol')
        for client in (owner, carol):
            assert client.put('/api/sessions/one-chat/settings', json=tools).status_code == 200
    arena.restart()  # the store of carol is not open now
    with httpx.Client(base_url=arena.url, timeout=30) as again, httpx.Client(base_url=arena.url, timeout=30) as carol:
        login(again, 'owner')
        assert again.put('/api/config', json={**config, 'mcp_servers': []}).status_code == 200
        assert again.put('/api/config', json={**config, 'mcp_servers': [server]}).status_code == 200
        login(carol, 'carol')
        for client in (again, carol):
            assert kept(client)['tools'] == {'pane-1': ['web_search']}


def test_a_model_elsewhere_is_refused_in_words(arena, engine, tmp_path):
    config = arena.get('/api/config').json()
    cloud = {'id': 'cloud', 'name': 'Cloud', 'kind': 'openai', 'base_url': 'https://api.example.com/v1', 'model': 'big'}
    assert arena.put('/api/config', {**config, 'engines': [*config['engines'], cloud]}).status_code == 200
    folder = {'workdir': str(tmp_path), 'workspace_mode': 'readonly'}
    assert arena.put('/api/sessions/one-chat/settings', {'tools': {'pane-1': ['todo']}, **folder}).status_code == 200
    for more, name in (({'tools': ['todo']}, 'Checklist'), (folder, 'The project folder')):
        refused = ask(arena, engine_id='cloud', model='big', **more)
        assert refused.status_code == 422 and refused.json()['detail'].startswith(name + ' works only with a model on your own computers')
