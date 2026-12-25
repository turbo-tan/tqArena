"""A pinned Room stays at the top of the list."""
import httpx

from tq_arena.store import DuckDBStore


def test_pinned_rooms_come_first_and_pinning_is_no_activity(tmp_path):
    store = DuckDBStore(tmp_path / 'history.duckdb')
    team, other = store.create_room({}), store.create_room({})
    before = store.room(team['id'])['updated']
    assert store.pin_room(team['id'], True)
    assert [r['id'] for r in store.rooms()] == [team['id'], other['id']]
    assert store.room(team['id'])['updated'] == before
    assert store.pin_room(team['id'], False)
    assert [r['id'] for r in store.rooms()] == [other['id'], team['id']]
    assert not store.pin_room('missing', True)
    store.close()


def test_pin_over_http(arena):
    owner = httpx.Client(base_url=arena.url, trust_env=False, timeout=10)
    room = owner.post('/api/rooms', json={'settings': {'speakers': 2}}).json()['id']
    path = f'/api/rooms/{room}/pin'
    assert owner.put(path, json={'pinned': True}).json() == {'pinned': True}
    settings = owner.get(f'/api/rooms/{room}').json()['settings']
    assert settings['pinned'] is True and settings['speakers'] == 2
    assert owner.put(path, json={'pinned': 'yes'}).status_code == 422
    assert owner.put('/api/rooms/' + '0' * 32 + '/pin', json={'pinned': True}).status_code == 404
    copy = owner.post('/api/rooms', json={'clone_from': room}).json()
    assert copy['settings']['speakers'] == 2 and copy['settings']['pinned'] is False
