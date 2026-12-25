"""The one list of Rooms, tasks and direct messages."""
from test_loom import agent, ok, verb


def test_every_kind_is_in_the_list(arena):
    keys = {name: agent(arena, name)['key'] for name in ('maple', 'river')}
    room = arena.post('/api/rooms', {}).json()['id']
    task = ok(verb(arena, keys['maple'], 'create_task', title='Closed days', goal='G', idempotency_key='a'))['id']
    direct = arena.post('/api/loom/chats/maple', {}).json()['room']
    ok(verb(arena, keys['maple'], 'send_message', body='Good morning'))
    ok(arena.put(f'/api/rooms/{room}/pin', {'pinned': True}))
    rows = {(r['kind'], r['id']): r for r in ok(arena.get('/api/conversations'))['conversations']}
    assert set(rows) == {('room', room), ('task', task), ('dm', direct), ('dm', None)}
    assert rows['room', room]['pinned'] and rows['room', room]['last_seq'] == 0
    assert (rows['task', task]['title'], rows['task', task]['state']) == ('Closed days', 'queued')
    one = rows['dm', direct]
    assert (one['title'], one['last_text'], one['last_author'], one['news_seq'], one['status']) == ('@maple', 'Good morning', 'maple', 1, 'working')
    assert (rows['dm', None]['agent'], rows['dm', None]['status']) == ('river', 'never')


def test_newest_activity_first_and_my_own_message_is_no_news(arena):
    first, second = (arena.post('/api/rooms', {}).json()['id'] for _ in range(2))
    ids = lambda: [r['id'] for r in ok(arena.get('/api/conversations'))['conversations']]
    assert ids() == [second, first]
    assert arena.post(f'/api/rooms/{first}/comment', {'content': 'Which day is free?'}).status_code == 201
    assert ids() == [first, second]
    row = ok(arena.get('/api/conversations'))['conversations'][0]
    assert (row['title'], row['last_seq'], row['news_seq']) == ('Which day is free?', 1, 0)


def test_no_room_is_too_old_for_the_list(arena):
    """/api/rooms ends after 100: with many tasks the older Rooms were missing and their links opened another Room."""
    old = arena.post('/api/rooms', {}).json()['id']
    for _ in range(100):
        arena.post('/api/rooms', {})
    assert old not in [r['id'] for r in arena.get('/api/rooms').json()['rooms']]
    assert old in [r['id'] for r in ok(arena.get('/api/conversations'))['conversations']]
