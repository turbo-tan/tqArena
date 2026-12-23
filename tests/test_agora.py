"""Room routing and real HTTP streaming against scripted fixture engines."""
import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest

from tq_arena.agora import RoomManager, mentions, render_thread, settings
from tq_arena.store import DuckDBStore


def test_mentions_ignore_untrusted_markup():
    text = '@alpha "@beta" `@beta`\n> @beta\n```python\n@beta\n```\n~~~txt\n@beta\n~~~\n@unknown'
    assert mentions(text, ['alpha', 'beta']) == ['alpha']
    assert mentions('@all', ['alpha', 'beta']) == []
    assert mentions('@all', ['alpha', 'beta'], True) == ['alpha', 'beta']
    assert mentions('@a @b @c', ['a', 'b', 'c']) == ['a', 'b']


def test_room_store_migration_restart(tmp_path):
    path = tmp_path / 'rooms.db'
    store = DuckDBStore(path)
    r = store.create_room(settings({}))
    p = dict(slug='alpha', profile_id='p', role='critic', card={}, muted=False, pinned=False, budget={'cooldown': 1})
    store.put_room_participant(r['id'], p)
    m = store.append_room_message(r['id'], 'human', 'human', 'Hello')
    store.room_decision(r['id'], m['seq'], 'route', {'selected': ['alpha']})
    store.set_room_cursor(r['id'], 'alpha', 1)
    store.close()
    store = DuckDBStore(path)
    assert store.room(r['id'])['messages'][0]['content'] == 'Hello'
    assert store.room(r['id'])['participants'][0]['slug'] == 'alpha'
    assert store.room_decisions(r['id'])[0]['body']['selected'] == ['alpha']
    assert store.rooms()[0]['id'] == r['id']
    store.close()


def test_thread_roles_and_private_reasoning():
    r = {'participants': [{'slug': 'a'}, {'slug': 'b'}], 'messages': [
        {'author': 'human', 'kind': 'human', 'content': 'Hi', 'reasoning': ''},
        {'author': 'b', 'kind': 'model', 'content': 'Other', 'reasoning': 'PRIVATE'},
        {'author': 'a', 'kind': 'model', 'content': 'Own', 'reasoning': 'PRIVATE'},
    ]}
    result = render_thread(r, {'slug': 'a', 'role': 'critic'}, {'params': {}})
    assert 'PRIVATE' not in json.dumps(result)
    assert [m['role'] for m in result] == ['system', 'user', 'assistant', 'user']
    assert '[b]: Other' in result[1]['content']


def configured_room(arena, models=('tag-beta', 'tag-alpha', 'gamma'), config=None):
    cfg = arena.get('/api/config').json()
    cfg['engines'].append({'id': 'scripted', 'name': 'Scripted test only', 'kind': 'test', 'base_url': 'mock', 'model': 'script:alpha'})
    assert httpx.put(arena.url + '/api/config', json=cfg).status_code == 200
    room = arena.post('/api/rooms', {'settings': config or {}}).json()
    rid = room['id']
    for slug, model in zip(('alpha', 'beta', 'gamma'), models):
        profile = arena.post('/api/profiles', {'engine': 'scripted', 'model': 'script:' + model, 'name': slug, 'params': {'thinking': False}})
        assert profile.status_code == 201, profile.text
        r = arena.post(f'/api/rooms/{rid}/participants', {'slug': slug, 'profile_id': profile.json()['id'], 'role': 'reviewer', 'card': {'family': 'fixture'}, 'budget': {'cooldown': 0}})
        assert r.status_code == 200, r.text
    return rid


def wait_room(arena, rid):
    end = time.monotonic() + 12
    while time.monotonic() < end:
        r = arena.get('/api/rooms/' + rid).json()
        if not r['running']:
            return r
        time.sleep(.04)
    raise AssertionError('room never stopped')


def test_scripted_room_limits_synthesis_restart(arena):
    rid = configured_room(arena, config={'reply_limit': 3, 'anti_echo': False})
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '@alpha start'}).status_code == 202
    r = wait_room(arena, rid)
    models = [m for m in r['messages'] if m['kind'] == 'model']
    assert len([m for m in r['messages'] if m['author'] != 'human']) == 4
    assert models[0]['author'] == 'alpha'
    assert models[1]['author'] == 'beta'
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '@gamma another question'}).status_code == 202
    r = wait_room(arena, rid)
    assert any(m['author'] == 'gamma' for m in r['messages'])
    assert arena.post(f'/api/rooms/{rid}/synthesize', {}).status_code == 202
    r = wait_room(arena, rid)
    assert r['messages'][-1]['kind'] == 'merge'
    assert len(arena.get(f'/api/rooms/{rid}/decisions').json()['decisions']) > 0
    arena.restart()
    assert len(arena.get(f'/api/rooms/{rid}').json()['messages']) == len(r['messages'])


def test_stop_preserves_partial_and_blocks_settings(arena):
    rid = configured_room(arena, models=('slow',), config={'reply_limit': 0})
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '@alpha wait'}).status_code == 202
    time.sleep(.5)
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': 'race'}).status_code == 409
    assert httpx.patch(arena.url + f'/api/rooms/{rid}/settings', json={'speakers': 2}).status_code == 409
    r = arena.post(f'/api/rooms/{rid}/stop', {}).json()
    assert r['running'] is False
    assert r['messages'][-1]['author'] == 'alpha'
    assert r['messages'][-1]['content']
    runs = arena.get('/api/runs').json()
    assert 'interrupted' in json.dumps(runs)


def test_human_commands_and_model_privileges(arena):
    rid = configured_room(arena, models=('commands', 'beta'), config={'reply_limit': 8})
    arena.post(f'/api/rooms/{rid}/messages', {'content': '@alpha start'})
    r = wait_room(arena, rid)
    assert len(r['messages']) == 2
    assert all(not p['muted'] and not p['pinned'] for p in r['participants'])
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '/mute alpha'}).status_code == 202
    r = arena.get('/api/rooms/' + rid).json()
    assert next(p for p in r['participants'] if p['slug'] == 'alpha')['muted']
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '/unmute alpha'}).status_code == 202
    assert not next(p for p in arena.get('/api/rooms/' + rid).json()['participants'] if p['slug'] == 'alpha')['muted']


def test_limits_and_cooldown_selection():
    manager = RoomManager(SimpleNamespace())
    p = lambda s: dict(slug=s, muted=False, pinned=False, role='reviewer', budget={'cooldown': 1})
    room = {'participants': [p('a'), p('b'), p('c')], 'settings': settings({'speakers': 1})}
    assert manager.choose(room, {'content': '@b'}, False, {'b': 0}, 1) == [] or all(p['slug'] != 'b' for p in manager.choose(room, {'content': '@b'}, False, {'b': 0}, 1))
    assert [p['slug'] for p in manager.choose(room, {'content': '@b'}, True, {'b': 0}, 1)] == ['b']
    with pytest.raises(ValueError):
        settings({'reply_limit': 99})


def test_initial_speakers_and_no_followups(arena):
    rid = configured_room(arena, models=('alpha', 'beta', 'gamma'), config={'reply_limit': 0, 'speakers': 2})
    arena.post(f'/api/rooms/{rid}/messages', {'content': '@all discuss'})
    r = wait_room(arena, rid)
    assert len([m for m in r['messages'] if m['kind'] == 'model']) == 2
    assert arena.post(f'/api/rooms/{rid}/messages', ['invalid']).status_code == 422
    assert httpx.patch(arena.url+f'/api/rooms/{rid}/settings', json={'speakers': 5}).status_code == 422


def test_same_host_lock_and_stream_cancellation(tmp_path):
    """Concurrent rooms using a shared GPU never enter the engine together."""
    store = DuckDBStore(tmp_path/'lock.db')
    engine = {'id': 'e', 'name': 'Fixture', 'base_url': 'mock', 'host_gpu': 'shared:0'}
    profiles = [{'id': 'p', 'engine': 'e', 'model': 'm', 'params': {}}]
    running, peak = 0, 0
    async def stream(*args):
        nonlocal running, peak
        running += 1; peak = max(peak, running)
        try:
            yield 'data: '+json.dumps({'type':'content', 'text':'partial'})+'\n\n'
            await asyncio.sleep(1)
        finally:
            running -= 1
    server = SimpleNamespace(get_store=lambda:store, load_profiles=lambda:profiles, load_config=lambda:{'engines':[engine]},
                             _stream_once=stream, _metrics=lambda *args:{}, _number=lambda v:v)
    from tq_arena.moderator import Moderator
    server.moderator = Moderator(server)
    manager = RoomManager(server)
    p = dict(slug='a',profile_id='p',role='',card={},muted=False,pinned=False,budget={'max_tokens':20,'cooldown':0})
    ids=[]
    for _ in range(2):
        r=store.create_room(settings({'reply_limit':0}));ids.append(r['id'])
        store.put_room_participant(r['id'],p)
    async def scenario():
        for rid in ids: manager.start(rid,'go')
        await asyncio.sleep(.1)
        await manager.close()
    asyncio.run(scenario())
    assert peak == 1 and running == 0
    assert all(not manager.room(rid)['running'] for rid in ids)
    assert store.room(ids[0])['messages'][-1]['content'] == 'partial'
    store.close()


def test_exact_echo_keeps_original_in_decisions(arena):
    rid = configured_room(arena, models=('echo', 'echo'), config={'speakers':2,'reply_limit':0})
    arena.post(f'/api/rooms/{rid}/messages', {'content':'@all discuss'})
    r = wait_room(arena,rid)
    assert sum(m['kind']=='folded' for m in r['messages']) == 1
    decisions=arena.get(f'/api/rooms/{rid}/decisions').json()['decisions']
    assert any(d['stage']=='echo' and d['body']['content']=='The same point.' for d in decisions)


def test_thread_rejects_oversized_latest_legacy_turn():
    room = {'participants': [{'slug': 'a'}], 'messages': [
        {'author': 'human', 'kind': 'human', 'content': 'x' * 250000},
    ]}
    with pytest.raises(ValueError, match='latest room message'):
        render_thread(room, {'slug': 'a', 'role': 'critic'}, {'params': {}})
    room['messages'].append({'author': 'human', 'kind': 'human', 'content': 'Latest question'})
    wire = render_thread(room, {'slug': 'a', 'role': 'critic'}, {'params': {}})
    assert 'Earlier messages were omitted' in wire[0]['content']
    assert wire[1]['content'] == '[human]: Latest question'


def test_crew_setup_commands_work_before_any_role_exists(arena):
    rid = configured_room(arena, config={'reply_limit': 0})
    for cmd in ('/crew role @alpha orchestrator Keep plans short', '/squad role beta worker', '/crew set max_rounds=3'):
        assert arena.post(f'/api/rooms/{rid}/messages', {'content': cmd}).status_code == 202, cmd
    r = arena.get('/api/rooms/' + rid).json()
    crew = r['settings']['crew']
    assert crew['roles']['alpha'] == {'kind': 'orchestrator', 'prompt': 'Keep plans short'} and crew['roles']['beta']['kind'] == 'worker' and crew['max_rounds'] == 3
    assert any('@alpha is the orchestrator' in m['content'] for m in r['messages'] if m['kind'] == 'system')
    bad = arena.post(f'/api/rooms/{rid}/messages', {'content': '/crew role nobody worker'})
    assert bad.status_code == 422 and 'participant' in bad.text
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '/crew role beta boss'}).status_code == 422


def test_clear_room_removes_messages_and_decisions_keeping_participants(arena):
    rid = configured_room(arena, config={'reply_limit': 0})
    arena.post(f'/api/rooms/{rid}/messages', {'content': '@alpha first topic'})
    before = wait_room(arena, rid)
    assert len(before['messages']) >= 2
    cleared = arena.post(f'/api/rooms/{rid}/clear', {})
    assert cleared.status_code == 200, cleared.text
    body = cleared.json()
    assert body['messages'] == []
    assert [p['slug'] for p in body['participants']] == ['alpha', 'beta', 'gamma']
    assert arena.get(f'/api/rooms/{rid}/decisions').json()['decisions'] == []


def test_patch_and_delete_room_participant_updates_chair_and_crew_roles(arena):
    rid = configured_room(arena, models=('alpha', 'beta'), config={'chair': 'alpha', 'reply_limit': 0})
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '/crew role alpha worker Keep concise'}).status_code == 202
    assert httpx.patch(f'{arena.url}/api/rooms/{rid}/participants/alpha', json={'slug': 'beta'}, timeout=15).status_code == 422
    assert httpx.patch(f'{arena.url}/api/rooms/{rid}/participants/alpha', json={'slug': 'human'}, timeout=15).status_code == 422

    res = httpx.patch(f'{arena.url}/api/rooms/{rid}/participants/alpha', json={'slug': 'planner', 'role': 'lead'}, timeout=15)
    assert res.status_code == 200, res.text
    snap = res.json()
    slugs = [p['slug'] for p in snap['participants']]
    assert slugs == ['beta', 'planner']
    planner = next(p for p in snap['participants'] if p['slug'] == 'planner')
    assert planner['role'] == 'lead'
    assert snap['settings']['chair'] == 'planner'
    assert snap['settings']['crew']['roles'] == {'planner': {'kind': 'worker', 'prompt': 'Keep concise'}}

    removed = httpx.delete(f'{arena.url}/api/rooms/{rid}/participants/planner', timeout=15)
    assert removed.status_code == 200, removed.text
    after = removed.json()
    assert [p['slug'] for p in after['participants']] == ['beta']
    assert after['settings']['chair'] == 'auto'
    assert after['settings']['crew']['roles'] == {}


def test_a_message_that_names_somebody_gets_one_answer(arena):
    """Follow-ups come when nobody is named, or when the answer itself names the next person."""
    rid = configured_room(arena, models=('alpha', 'beta', 'gamma'), config={'reply_limit': 3, 'speakers': 1})
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '@gamma what is a tide?'}).status_code == 202
    assert [m['author'] for m in wait_room(arena, rid)['messages'] if m['kind'] == 'model'] == ['gamma']
