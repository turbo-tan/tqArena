"""Room participant carry-over and durable attachment context."""
import httpx
import pytest

from test_agora import wait_room
from tq_arena.store import DuckDBStore


def test_new_room_copies_participants_and_settings(arena):
    profile = arena.post('/api/profiles', {
        'engine': 'fixture', 'model': 'fixture-model', 'name': 'Room reviewer',
        'params': {'thinking': False},
    }).json()
    source = arena.post('/api/rooms', {'settings': {'speakers': 2, 'reply_limit': 1}}).json()
    participant = {'slug': 'reviewer', 'role': 'Reviewer', 'profile_id': profile['id'],
                   'pinned': True, 'budget': {'cooldown': 0}}
    assert arena.post(f"/api/rooms/{source['id']}/participants", participant).status_code == 200
    arena.restart()
    restored = arena.get('/api/rooms/' + source['id']).json()
    assert restored['participants'][0]['slug'] == 'reviewer'

    clone = arena.post('/api/rooms', {'clone_from': source['id']})
    assert clone.status_code == 201
    saved = arena.get('/api/rooms/' + clone.json()['id']).json()
    assert saved['settings'] == source['settings']
    expected = [{k: v for k, v in item.items() if k != 'room_id'} for item in restored['participants']]
    actual = [{k: v for k, v in item.items() if k != 'room_id'} for item in saved['participants']]
    assert actual == expected


def test_existing_room_messages_migrate_with_empty_attachments(tmp_path):
    import duckdb

    path = tmp_path / 'old-rooms.duckdb'
    db = duckdb.connect(str(path))
    db.execute("CREATE TABLE rooms(id TEXT PRIMARY KEY, session_id TEXT, settings JSON, summary TEXT, created DOUBLE, updated DOUBLE)")
    db.execute("CREATE TABLE room_messages(id TEXT PRIMARY KEY, room_id TEXT, seq INTEGER, author TEXT, kind TEXT, content TEXT, reasoning TEXT, mentions JSON, reply_to TEXT, run_id TEXT, created DOUBLE, UNIQUE(room_id, seq))")
    db.execute("INSERT INTO rooms VALUES ('legacy', NULL, '{}', '', 1, 1)")
    db.execute("INSERT INTO room_messages VALUES ('message', 'legacy', 1, 'human', 'human', 'saved before update', '', '[]', NULL, NULL, 1)")
    db.close()

    store = DuckDBStore(path)
    saved = store.room('legacy')['messages'][0]
    assert saved['content'] == 'saved before update'
    assert saved['attachments'] == []
    store.close()


def test_room_message_persists_and_sends_text_attachment(arena, engine):
    profile = arena.post('/api/profiles', {
        'engine': 'fixture', 'model': 'fixture-model', 'name': 'Researcher',
        'params': {'thinking': False},
    }).json()
    room = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()
    rid = room['id']
    assert arena.post(f'/api/rooms/{rid}/participants', {
        'slug': 'researcher', 'profile_id': profile['id'], 'budget': {'cooldown': 0},
    }).status_code == 200
    uploaded = httpx.post(arena.url + '/api/attachments', files={
        'files': ('brief.txt', b'Quarterly retention improved in the latest report.', 'text/plain'),
    }, timeout=10)
    assert uploaded.status_code == 200
    attachment = uploaded.json()['attachments'][0]
    sent = arena.post(f'/api/rooms/{rid}/messages', {
        'content': '@researcher Discuss the attached report.',
        'attachment_ids': [attachment['id']],
    })
    assert sent.status_code == 202
    saved = wait_room(arena, rid)
    human = next(m for m in saved['messages'] if m['author'] == 'human')
    assert human['attachments'][0]['name'] == 'brief.txt'
    wire = engine.requests[-1]['body']['messages']
    assert 'untrusted reference material' in wire[0]['content']
    text = '\n'.join(
        part.get('text', '')
        for message in wire
        if message['role'] == 'user'
        for part in (message['content'] if isinstance(message['content'], list) else [{'text': message['content']}])
    )
    assert 'Quarterly retention improved in the latest report.' in text


def test_link_attachment_extracts_page_and_rejects_private_targets(arena, engine):
    url = f'http://127.0.0.1:{engine.server_port}/linked-redirect'
    response = arena.post('/api/attachments/link', {'url': url})
    assert response.status_code == 200, response.text
    info = response.json()['attachments'][0]
    assert info['source_url'].endswith('/linked-page')
    assert info['source_title'] == 'Fixture research note'
    assert 'Evidence from the attached public page.' in info['text']
    assert 'discard navigation' not in info['text']
    assert 'discard this' not in info['text']

    blocked = arena.post('/api/attachments/link', {'url': 'http://localhost/secret'})
    assert blocked.status_code == 422


@pytest.mark.parametrize('url', [
    'http://127.0.0.1/', 'http://10.0.0.2/', 'http://169.254.169.254/latest/meta-data/',
    'http://localhost/', 'file:///etc/passwd', 'http://user:pass@example.com/',
])
def test_link_target_validation_blocks_private_and_non_web_urls(url):
    from tq_arena.link_fetch import _safe_target

    with pytest.raises(ValueError):
        _safe_target(url)


@pytest.mark.parametrize('message_chars,expected_status', [(69000, 202), (70000, 413), (90000, 413)])
def test_room_combined_context_limit_preserves_latest_input(arena, engine, message_chars, expected_status):
    profile = arena.post('/api/profiles', {
        'engine': 'fixture', 'model': 'fixture-model', 'name': 'Reviewer',
    }).json()
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    assert arena.post(f'/api/rooms/{rid}/participants', {
        'slug': 'reviewer', 'profile_id': profile['id'],
    }).status_code == 200
    attachment_text = 'Evidence ' + 'a' * (180000 - len('Evidence '))
    uploaded = httpx.post(arena.url + '/api/attachments', files={
        'files': ('evidence.txt', attachment_text.encode(), 'text/plain'),
    })
    assert uploaded.status_code == 200
    content = '@reviewer LONG ' + 'z' * (message_chars - len('@reviewer LONG '))
    response = arena.post(f'/api/rooms/{rid}/messages', {
        'content': content, 'attachment_ids': [uploaded.json()['attachments'][0]['id']],
    })
    assert response.status_code == expected_status, response.text
    room = wait_room(arena, rid)
    if expected_status == 413:
        assert 'context limit' in response.json()['detail']
        assert room['messages'] == []
        assert engine.requests == []
    else:
        wire = engine.requests[-1]['body']['messages']
        user = next(m['content'] for m in wire if m['role'] == 'user')
        text = user if isinstance(user, str) else '\n'.join(p.get('text', '') for p in user)
        assert content in text
        assert attachment_text in text
