"""Engine failures name the engine, keep the engine's own reason and say what to check."""
import json

import pytest

from tq_arena.server import engine_error_text
from test_agora import wait_room
from test_backend import chat_events, final

ENG = {'id': 'local', 'name': 'TQLLM tqserve', 'api_key': 'sk-secret-123456'}


def test_engine_error_text_json_reason_and_hint():
    text = engine_error_text(ENG, 400, json.dumps({'error': {'message': 'model "qwen9" not found', 'type': 'invalid_request_error'}}).encode())
    assert text.startswith('TQLLM tqserve refused the request (HTTP 400): model "qwen9" not found.')
    assert 'check the model' in text


def test_engine_error_text_status_hints_and_shapes():
    assert 'API key' in engine_error_text(ENG, 401, b'{"error":"bad key"}')
    assert 'base URL' in engine_error_text(ENG, 404, b'Not Found')
    assert 'model server is running' in engine_error_text(ENG, 502, b'<html><body>Bad gateway</body></html>')
    assert '<html>' not in engine_error_text(ENG, 502, b'<html><body>Bad gateway</body></html>')
    assert 'field required' in engine_error_text(ENG, 422, b'{"detail":[{"msg":"field required"}]}')
    assert engine_error_text({'id': 'x'}, 429, b'').startswith('x refused the request (HTTP 429). ')


def test_engine_error_text_redacts_key_and_bounds_length():
    text = engine_error_text(ENG, 400, ('{"error":"key sk-secret-123456 ' + 'x' * 900 + '"}').encode())
    assert 'sk-secret-123456' not in text and '[key]' in text
    assert len(text) < 450


def test_chat_http_error_names_engine_and_reason(arena):
    _, events = chat_events(arena, 'HTTP_ERROR')
    message = next(e['message'] for e in events if e['type'] == 'error')
    assert 'Controlled HTTP fixture' in message and 'HTTP 503' in message
    assert 'fixture engine rejected request' in message
    assert 'HTTPStatusError' not in message
    assert final(events)['status'] == 'failed'


def test_room_http_error_names_engine_and_reason(arena):
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Writer'}).json()
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    arena.post(f'/api/rooms/{rid}/participants', {'slug': 'writer', 'profile_id': profile['id']})
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '@writer HTTP_ERROR'}).status_code == 202
    room = wait_room(arena, rid)
    failed = next(m for m in room['messages'] if m['kind'] != 'human')
    blob = json.dumps(failed)
    assert 'fixture engine rejected request' in blob and 'HTTP 503' in blob
    assert 'Provider returned HTTP' not in blob


@pytest.mark.e2e
@pytest.mark.critical
def test_room_error_is_shown_as_an_error(page, arena):
    from playwright.sync_api import expect
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Writer'}).json()
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    arena.post(f'/api/rooms/{rid}/participants', {'slug': 'writer', 'profile_id': profile['id']})
    page.goto(arena.url + '/?room=' + rid)
    page.get_by_label('Room message', exact=True).fill('@writer HTTP_ERROR')
    page.get_by_role('button', name='Send to room', exact=True).click()
    error = page.locator('#roomThread .room-error')
    expect(error).to_contain_text('@writer could not answer')
    expect(error.locator('code')).to_contain_text('Controlled HTTP fixture')
    assert page.evaluate("getComputedStyle(document.querySelector('#roomThread .room-error')).color") != page.evaluate("getComputedStyle(document.body).color")
