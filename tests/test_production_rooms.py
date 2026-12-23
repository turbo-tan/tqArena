"""Crash, rollback and malformed-input gates with disposable data."""
import json
import time

import httpx
import pytest

from test_agora import configured_room, wait_room
from tq_arena.agora import render_thread, settings
from tq_arena.store import DuckDBStore


def test_crash_recovers_partial_room_reply(arena):
    rid = configured_room(arena, models=('slow',), config={'reply_limit': 0})
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '@alpha wait'}).status_code == 202
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        room = arena.get('/api/rooms/' + rid).json()
        if any(m['author'] == 'alpha' and m['content'] and m.get('status') == 'running' for m in room['messages']):
            break
        time.sleep(.03)
    else:
        pytest.fail('No durable partial reply before termination')
    arena.process.kill(); arena.process.wait(timeout=5); arena.log.close(); arena.process = None
    arena.start()
    room = arena.get('/api/rooms/' + rid).json()
    partial = next(m for m in room['messages'] if m['author'] == 'alpha')
    assert partial['status'] == 'interrupted' and partial['content']
    assert not room['running']
    assert partial['content'] not in json.dumps(render_thread(room, room['participants'][0], {'params': {}}))
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '@alpha retry'}).status_code == 202
    assert wait_room(arena, rid)['messages'][-1]['status'] == 'completed'


def test_room_finish_rolls_back_all_tables(tmp_path, monkeypatch):
    store = DuckDBStore(tmp_path / 'atomic.db')
    rid = store.create_room(settings({}))['id']
    store.start_room_run(rid, 'alpha', 'run-1', None)
    store.checkpoint_room_run('run-1', 'partial', '')
    run = dict(id='run-1', session_id=rid, metrics={'completion_tokens': 2}, content='complete', reasoning='', error=None)
    original = store.record_run
    def fail(_):
        raise RuntimeError('Injected storage failure')
    monkeypatch.setattr(store, 'record_run', fail)
    with pytest.raises(RuntimeError, match='Injected'):
        store.finish_room_run(rid, run, 'completed', 'model', 'complete', [])
    message = store.room(rid)['messages'][0]
    assert message['content'] == 'partial' and message['status'] == 'running'
    monkeypatch.setattr(store, 'record_run', original)
    store.finish_room_run(rid, run, 'completed', 'model', 'complete', [])
    message = store.room(rid)['messages'][0]
    assert message['content'] == 'complete' and message['status'] == 'completed'
    assert message['metrics']['completion_tokens'] == 2
    store.close()


def test_bad_room_payloads_are_422(arena):
    rid = configured_room(arena, models=('alpha',))
    base = arena.get('/api/rooms/' + rid).json()['participants'][0]
    for change in ({'slug': []}, {'card': {'family': []}}, {'card': {'keywords': [1]}}):
        assert arena.post(f'/api/rooms/{rid}/participants', base | change).status_code == 422
    assert httpx.post(arena.url + f'/api/rooms/{rid}/messages', content=b'{broken', headers={'Content-Type': 'application/json'}).status_code == 422
    assert httpx.patch(arena.url + f'/api/rooms/{rid}/settings', json={'chair': 'bad chair'}).status_code == 422


def test_removed_profile_fails_before_human_message_is_saved(arena):
    rid = configured_room(arena, models=('alpha',))
    p = arena.get('/api/rooms/' + rid).json()['participants'][0]
    assert httpx.delete(arena.url + '/api/profiles/' + p['profile_id']).status_code == 200
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '@alpha hello'}).status_code == 422
    assert arena.get('/api/rooms/' + rid).json()['messages'] == []


@pytest.mark.parametrize('profile_limit,room_limit', [(16,128),(128,16)])
def test_profile_and_room_output_budgets_both_apply(arena, engine, profile_limit, room_limit):
    profile = arena.post('/api/profiles', {'engine':'fixture','model':'fixture-model','name':'Limited','params':{'max_tokens':profile_limit}}).json()
    rid = arena.post('/api/rooms',{'settings':{'reply_limit':0}}).json()['id']
    assert arena.post(f'/api/rooms/{rid}/participants',{'slug':'reviewer','profile_id':profile['id'],'budget':{'max_tokens':room_limit,'cooldown':0}}).status_code == 200
    assert arena.post(f'/api/rooms/{rid}/messages',{'content':'@reviewer Hello'}).status_code == 202
    wait_room(arena,rid)
    assert engine.requests[-1]['body']['max_tokens'] == min(profile_limit,room_limit)
