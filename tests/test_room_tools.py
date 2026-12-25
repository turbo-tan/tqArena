"""Profile-selected room tools over real HTTP and MCP transports."""
import os
from pathlib import Path
import sys

import httpx
import pytest

from test_agora import wait_room


def room_with_profile(arena, tools, params=None):
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Tool reviewer', 'tools': tools, 'params': params or {}})
    assert profile.status_code == 201, profile.text
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    assert arena.post(f'/api/rooms/{rid}/participants', {'slug': 'reviewer', 'profile_id': profile.json()['id'], 'budget': {'cooldown': 0}}).status_code == 200
    # Only the tools of the profile here; those of the Room are in test_room_tool_choice.py.
    assert httpx.patch(f'{arena.url}/api/rooms/{rid}/tools', json={'tool': 'web_search', 'on': False}).json() == {'tools': []}
    return rid


@pytest.mark.parametrize('round_limit', [3, None, ''])
def test_room_web_tool_round_trip_and_trace(arena, engine, round_limit):
    rid = room_with_profile(arena, ['web_search'], {'max_tokens': 128, 'max_tool_rounds': round_limit, 'system': 'Custom reviewer guidance.'})
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '@reviewer TOOL STRICT_WIRE'}).status_code == 202
    answer = wait_room(arena, rid)['messages'][-1]
    assert answer['status'] == 'completed', answer
    call = answer['metrics']['tool_calls'][0]
    assert call['name'] == 'web_search' and call['result']
    assert answer['metrics']['completion_tokens'] == 26
    assert answer['metrics']['decode_tps'] is None
    assert len(engine.requests) == 2
    first, second = [r['body'] for r in engine.requests]
    assert second['max_tokens'] == first['max_tokens'] - 2
    assert 'Custom reviewer guidance.' in first['messages'][0]['content']
    assert 'Available tools: web_search' in first['messages'][0]['content']
    assert second['messages'][-1]['role'] == 'tool'
    arena.restart()
    assert arena.get(f'/api/rooms/{rid}').json()['messages'][-1]['metrics']['tool_calls'] == answer['metrics']['tool_calls']


@pytest.mark.parametrize('tools,params,error', [([], {}, 'not offered'), (['web_search'], {'max_tool_rounds': 0}, 'round limit'), (['web_search'], {'max_tokens': 2}, 'token budget')])
def test_room_tool_authorization_and_limits(arena, engine, tools, params, error):
    rid = room_with_profile(arena, tools, params)
    arena.post(f'/api/rooms/{rid}/messages', {'content': '@reviewer TOOL'})
    answer = wait_room(arena, rid)['messages'][-1]
    assert answer['status'] == 'failed' and error in answer['error'], answer
    assert len(engine.requests) == 1
    assert answer['metrics']['tool_calls'] == []


def test_a_room_model_that_keeps_searching_still_answers(arena, engine):
    rid = room_with_profile(arena, ['web_search'], {'max_tokens': 256, 'max_tool_rounds': 2})
    arena.post(f'/api/rooms/{rid}/messages', {'content': '@reviewer TOOL_AGAIN'})
    answer = wait_room(arena, rid)['messages'][-1]
    assert answer['status'] == 'completed' and answer['content'], answer
    assert len(answer['metrics']['tool_calls']) == 2
    assert 'tools' not in engine.requests[-1]['body']


def test_room_real_mcp_round_trip(arena, engine):
    cfg = arena.get('/api/config').json()
    python = os.environ.get('ARENA_TEST_PYTHON', str(Path(__file__).resolve().parents[1] / '.venv/bin/python'))
    if not Path(python).exists():
        python = sys.executable
    cfg['mcp_servers'] = [{'id': 'fixture', 'transport': 'stdio', 'command': python, 'args': [str(Path(__file__).with_name('mcp_fixture.py'))], 'enabled': True}]
    response = httpx.put(arena.url + '/api/config', json=cfg, timeout=30)
    assert response.status_code == 200, response.text
    rid = room_with_profile(arena, ['mcp:fixture'])
    arena.post(f'/api/rooms/{rid}/messages', {'content': '@reviewer MCP_TOOL STRICT_WIRE'})
    answer = wait_room(arena, rid)['messages'][-1]
    assert answer['status'] == 'completed', answer
    assert answer['metrics']['tool_calls'][0]['name'] == 'fixture__echo'
    assert 'from UI' in answer['metrics']['tool_calls'][0]['result']
    assert 'web_search' not in [t['function']['name'] for t in engine.requests[0]['body']['tools']]


@pytest.mark.parametrize('text, offered', [('@reviewer TOOL draw a sun with three.js', False), ('@reviewer TOOL draw a red cube', True),
                                           ('@reviewer TOOL show a spinning 3D cube', False)])
def test_room_offers_draw_only_for_pictures_not_code(arena, engine, text, offered):
    rid = room_with_profile(arena, ['generate_image'], {'max_tokens': 128})
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': text}).status_code == 202
    wait_room(arena, rid)
    first = next(r['body'] for r in engine.requests if r['path'].endswith('/chat/completions'))
    names = [t['function']['name'] for t in first.get('tools') or []]
    assert ('generate_image' in names) is offered


def test_every_search_of_an_answer_has_its_own_id(arena, engine):
    """The page keeps the searches of an answer by id; the ones of a later step replaced the earlier ones."""
    from test_backend import chat_events
    rid = room_with_profile(arena, ['web_search'], {'max_tokens': 256, 'max_tool_rounds': 3})
    arena.post(f'/api/rooms/{rid}/messages', {'content': '@reviewer TOOL_AGAIN SAME_IDS STRICT_WIRE'})
    answer = wait_room(arena, rid)['messages'][-1]
    assert answer['status'] == 'completed', answer
    ids = [call['id'] for call in answer['metrics']['tool_calls']]
    assert len(ids) == 3 and len(set(ids)) == 3 and ids[0] == 'call-fixture'
    _, events = chat_events(arena, 'TOOL_AGAIN SAME_IDS STRICT_WIRE', tools=['web_search'], params={'max_tool_rounds': 3})
    for kind in ('tool_call', 'tool_result'):
        ids = [e['id'] for e in events if e['type'] == kind]
        assert len(ids) == 3 and len(set(ids)) == 3
