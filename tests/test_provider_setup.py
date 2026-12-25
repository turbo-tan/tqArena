"""Provider setup uses HTTP fixtures and a disposable Codex protocol process."""
import json
import os
from pathlib import Path
import sys

import pytest
from playwright.sync_api import expect
from conftest import go


@pytest.fixture(autouse=True)
def codex_fixture(tmp_path, monkeypatch):
    methods = tmp_path / 'codex-methods.jsonl'
    script = tmp_path / 'codex-fixture'
    script.write_text('#!' + sys.executable + '\n' + '''
import json, sys
from pathlib import Path
def emit(value): print(json.dumps(value), flush=True)
for line in sys.stdin:
    message = json.loads(line)
    method = message.get('method')
    with Path(''' + repr(str(methods)) + ''').open('a') as log: log.write(json.dumps(message)+'\\n')
    if 'id' not in message: continue
    result = {}
    if method == 'account/read': result = {'account': {'type': 'chatgpt'}}
    if method == 'model/list': result = {'data': [{'id': 'codex-fixture-model', 'inputModalities': ['text']}]}
    if method == 'thread/start': result = {'thread': {'id': 'disposable-fixture-thread'}}
    emit({'id': message['id'], 'result': result})
    if method == 'turn/start':
        emit({'method': 'item/agentMessage/delta', 'params': {'delta': 'Disposable Codex fixture response'}})
        emit({'method': 'thread/tokenUsage/updated', 'params': {'tokenUsage': {'last': {'inputTokens': 10, 'outputTokens': 5}}}})
        emit({'method': 'turn/completed', 'params': {'turn': {'status': 'completed'}}})
''')
    script.chmod(0o700)
    home = tmp_path / 'codex-home'
    home.mkdir()
    monkeypatch.setenv('TQ_ARENA_CODEX_BIN', str(script))
    monkeypatch.setenv('CODEX_HOME', str(home))
    return methods


def test_codex_discovery_and_stream_without_api_key(arena, codex_fixture):
    engine = {'id': 'codex', 'name': 'Local Codex', 'kind': 'codex', 'base_url': 'codex', 'model': 'codex-fixture-model'}
    response = arena.post('/api/engines/test', {'engine': engine})
    assert response.status_code == 200
    assert response.json()['data'][0]['id'] == 'codex-fixture-model'
    assert 'turn/start' not in codex_fixture.read_text()
    config = arena.get('/api/config').json()
    assert arena.put('/api/config', {**config, 'engines': [engine]}).status_code == 200
    response = arena.post('/api/chat', {'engine_id': 'codex', 'session_id': 'codex-fixture-chat', 'pane_id': 'one', 'messages': [{'role': 'user', 'content': 'Hello'}], 'params': {'max_tokens': 64}, 'tools': []})
    assert response.status_code == 200
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ') and line != 'data: [DONE]']
    assert any(e.get('text') == 'Disposable Codex fixture response' for e in events)
    done = next(e for e in events if e['type'] == 'done')
    assert done['metrics']['completion_tokens'] == 5
    assert done['metrics']['decode_tps'] is None
    assert done['metrics']['source'] == 'usage_only'


def test_claude_discovery_sends_api_version_and_auth(arena, engine):
    # Request headers are verified by the actual HTTP fixture, not a patched client.
    config = arena.get('/api/config').json()
    claude = {**config['engines'][0], 'kind': 'anthropic', 'api_key': 'claude-fixture-key'}
    response = arena.post('/api/engines/test', {'engine': claude})
    assert response.status_code == 200
    assert engine.model_requests[-1]['authorization'] == 'Bearer claude-fixture-key'
    assert engine.model_requests[-1]['anthropic_version'] == '2026-10-21'


@pytest.mark.parametrize('thinking', [False, True])
def test_codex_room_ignores_legacy_thinking_overrides(arena, codex_fixture, thinking):
    from test_agora import wait_room
    config = arena.get('/api/config').json()
    engine = {'id': 'codex', 'name': 'Codex fixture', 'kind': 'codex', 'base_url': 'codex', 'model': 'codex-fixture-model'}
    assert arena.put('/api/config', {**config, 'engines': [engine]}).status_code == 200
    params = {'thinking': thinking, 'thinking_budget': 128, 'reasoning_effort': 'medium'}
    profile = arena.post('/api/profiles', {'engine': 'codex', 'model': 'codex-fixture-model', 'name': 'Legacy profile', 'params': params}).json()
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    assert arena.post(f'/api/rooms/{rid}/participants', {'slug': 'reviewer', 'profile_id': profile['id']}).status_code == 200
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '@reviewer Hello'}).status_code == 202
    result = wait_room(arena, rid)
    answer = next(m for m in result['messages'] if m['kind'] == 'model')
    assert answer['status'] == 'completed', answer.get('error')
    assert answer['content'] == 'Disposable Codex fixture response'
    assert answer['metrics']['completion_tokens'] == 5
    assert answer['metrics']['decode_tps'] is None
    calls = [json.loads(line) for line in codex_fixture.read_text().splitlines()]
    assert next(c for c in calls if c.get('method') == 'turn/start')['params']['effort'] == 'medium'
    assert arena.get('/api/profiles').json()['profiles'][0]['params'] == params


@pytest.mark.parametrize('supported', [False, True])
def test_room_respects_advertised_thinking_controls(arena, engine, supported):
    from test_agora import wait_room
    config = arena.get('/api/config').json()
    config['engines'][0]['capabilities'] = {'thinking': supported, 'reasoning_effort': supported}
    assert arena.put('/api/config', config).status_code == 200
    params = {'thinking': False, 'thinking_budget': 128, 'reasoning_effort': 'medium'}
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Capability check', 'params': params}).json()
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    arena.post(f'/api/rooms/{rid}/participants', {'slug': 'writer', 'profile_id': profile['id']})
    prompt = '@writer Hello' if supported else '@writer STRICT_FLAGS'
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': prompt}).status_code == 202
    result = wait_room(arena, rid)
    assert next(m for m in result['messages'] if m['kind'] == 'model')['status'] == 'completed'
    body = engine.requests[-1]['body']
    if supported:
        assert body['chat_template_kwargs'] == {'enable_thinking': False}
        assert body['thinking_budget'] == 128 and body['reasoning_effort'] == 'medium'
    else:
        assert not {'chat_template_kwargs', 'thinking_budget', 'reasoning_effort'}.intersection(body)


@pytest.mark.e2e
@pytest.mark.critical
def test_room_codex_profile_omits_unsupported_controls(page, arena):
    config = arena.get('/api/config').json()
    engine = {'id': 'codex', 'name': 'Codex fixture', 'kind': 'codex', 'base_url': 'codex', 'model': 'codex-fixture-model'}
    assert arena.put('/api/config', {**config, 'engines': [engine]}).status_code == 200
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    page.goto(arena.url + '/?room=' + rid)
    page.locator('#roomStartAction').click()
    page.locator('#roomSlug').fill('reviewer')
    page.locator('#roomAdd').click()
    expect(page.locator('#roomMembers')).to_contain_text('@reviewer')
    page.locator('#roomSetupToggle').click()
    page.get_by_role('button', name='Edit @reviewer').click()
    page.locator('#openProfilePage').click()
    page.locator('#rpName').fill('Codex reviewer')
    expect(page.locator('#rpThink')).to_be_hidden()
    # A setting that is not sent is not left out without a word
    expect(page.locator('#rpNoThink')).to_contain_text('does not say that thinking can be switched')
    expect(page.locator('#rpBudget')).to_be_hidden()
    page.locator('#rpSave').click()
    expect(page.locator('#roomPeople')).to_contain_text('Codex reviewer')
    profile = arena.get('/api/profiles').json()['profiles'][0]
    assert 'thinking' not in profile['params']
    page.get_by_label('Room message', exact=True).fill('@reviewer Hello')
    page.get_by_role('button', name='Send to room', exact=True).click()
    expect(page.locator('#roomThread')).to_contain_text('Disposable Codex fixture response')
    expect(page.locator('#roomSetup')).to_be_hidden()
    expect(page.locator('#roomThread')).not_to_contain_text('decode unavailable')


@pytest.mark.e2e
@pytest.mark.critical
@pytest.mark.parametrize('width', [390, 1280])
def test_cloud_provider_presets_and_discovered_model(page, arena, engine, width):
    page.set_viewport_size({'width': width, 'height': 900})
    go(page, 'settings', 'connections')
    page.locator('#engAdd').click()
    card = page.locator('#engConnect .onboarding')
    card.get_by_role('button', name='Use an API key').click()
    expect(card.locator('.ob-kind')).to_have_value('openai-api')  # Codex is there to choose, never chosen for you
    expect(card).to_contain_text('Messages go to this company and can cost money.')
    card.get_by_text('More options', exact=True).click()
    for provider, url in [('openai-api', 'https://api.openai.com/v1'), ('anthropic', 'https://api.anthropic.com/v1'), ('openrouter', 'https://openrouter.ai/api/v1'), ('deepseek', 'https://api.deepseek.com'), ('groq', 'https://api.groq.com/openai/v1')]:
        card.locator('.ob-kind').select_option(provider)
        expect(card.locator('.ob-url')).to_have_value(url)
        expect(card.locator('.ob-key')).to_be_visible()
        expect(card.locator('.ob-key')).to_have_value('')
        card.locator('.ob-key').fill('fixture-key-that-must-clear')
    card.locator('.ob-kind').select_option('openai-api')
    expect(card.locator('.ob-key')).to_have_value('')
    card.locator('.ob-url').fill(engine.url)
    card.locator('.ob-key').fill('provider-fixture-key')
    card.locator('.ob-connect').click()
    expect(card.locator('.ob-model')).to_be_visible()
    # Discovery alone must not save or start a model generation.
    assert len(arena.get('/api/config').json()['engines']) == 1
    assert not engine.requests
    card.locator('.ob-model').select_option('fixture-vision')
    card.locator('.ob-connect').scroll_into_view_if_needed()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    out = Path(os.environ.get('ARENA_TEST_ARTIFACTS', 'test-results'))
    out.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(out / f'provider-model-picker-{width}.png'))
    card.locator('.ob-connect').click()
    expect(page.locator('#notice')).to_contain_text('is connected')
    page.locator('#engList').get_by_role('button', name='New chat').last.click()
    expect(page.locator('#prompt')).to_be_focused()
    saved = arena.get('/api/config').json()['engines'][-1]
    assert saved['kind'] == 'openai-api' and saved['model'] == 'fixture-vision'
    expect(page.locator('.pane .eng')).to_have_value(saved['id'])
    from test_regressions_e2e import generate, finished
    generate(page, 'Hello cloud fixture')
    finished(page)
    request = engine.requests[-1]
    assert request['authorization'] == 'Bearer provider-fixture-key'
    assert request['body']['max_completion_tokens'] == 4096
    assert 'max_tokens' not in request['body'] and 'temperature' not in request['body']


@pytest.mark.e2e
@pytest.mark.critical
@pytest.mark.parametrize('width', [390, 1280])
def test_codex_setup_uses_managed_login_and_model_picker(page, arena, codex_fixture, width):
    page.set_viewport_size({'width': width, 'height': 900})
    go(page, 'settings', 'connections')
    page.locator('#engAdd').click()
    card = page.locator('#engConnect .onboarding')
    card.get_by_role('button', name='Use an API key').click()
    card.locator('.ob-kind').select_option('codex')
    expect(card.locator('.ob-url')).to_be_hidden()
    expect(card.locator('.ob-key')).to_be_hidden()
    card.locator('.ob-connect').click()  # one model there: no further question
    expect(page.locator('#notice')).to_contain_text('is connected')
    page.locator('#engList').get_by_role('button', name='New chat').last.click()
    expect(page.locator('#prompt')).to_be_focused()
    assert 'turn/start' not in codex_fixture.read_text()
    saved = arena.get('/api/config').json()['engines'][-1]
    assert saved['base_url'] == 'codex' and not saved['api_key_configured']
    expect(page.locator('.pane .eng')).to_have_value(saved['id'])
    from test_regressions_e2e import generate, finished
    generate(page, 'Hello Codex fixture')
    finished(page)
    expect(page.locator('.msg.asst')).to_contain_text('Disposable Codex fixture response')
