"""Claude through the program that is signed in on the computer with tqArena. A stand-in program answers here."""
import json
import os

import pytest
from playwright.sync_api import expect

from tq_arena.access import Principal
from tq_arena.claude_provider import ClaudeAdapter, text_messages
from tq_arena.documents import local_engine_reason
from tq_arena.team import CURRENT

FAKE = '''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["CLAUDE_FIXTURE_LOG"], "a") as log:
    log.write(json.dumps({"args": sys.argv[1:], "key": "ANTHROPIC_API_KEY" in os.environ, "cwd": os.getcwd()}) + "\\n")
if sys.argv[1:] == ["auth", "status"]:
    print(json.dumps({"loggedIn": not os.path.exists(os.environ["CLAUDE_FIXTURE_LOG"] + ".out")}))
else:
    sys.stdin.read()
    for value in ({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Claude fixture answer"}}},
                  {"type": "result", "is_error": False, "usage": {"input_tokens": 5, "output_tokens": 3}}):
        print(json.dumps(value), flush=True)
'''
ENGINE = {'id': 'claude-app', 'name': 'Claude', 'kind': 'claude', 'base_url': 'claude', 'model': '',
          'risk_accepted': {'warning': ClaudeAdapter.WARNING, 'at': '2026-12-24T11:00:00Z'}}


@pytest.fixture
def program(tmp_path, monkeypatch):
    path, log = tmp_path / 'claude', tmp_path / 'claude.log'
    path.write_text(FAKE)
    path.chmod(0o700)
    log.touch()
    monkeypatch.setenv('TQ_ARENA_CLAUDE_BIN', str(path))
    monkeypatch.setenv('CLAUDE_FIXTURE_LOG', str(log))
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'must-not-be-used')
    return log


def calls(log):
    return [json.loads(line) for line in log.read_text().splitlines()]


def test_nothing_starts_claude_until_somebody_connects_it(program, arena):
    assert arena.get('/api/setup/discovery').status_code == 200
    assert calls(program) == []


def test_sign_in_is_checked_and_an_api_key_is_never_used(program, arena):
    found = arena.post('/api/engines/test', {'engine': ENGINE})
    assert found.status_code == 200, found.text
    assert 'sonnet' in found.text
    assert calls(program)[-1]['args'] == ['auth', 'status'] and not any(c['key'] for c in calls(program))
    program.with_name('claude.log.out').touch()
    refused = arena.post('/api/engines/test', {'engine': ENGINE})
    assert refused.status_code >= 400 and 'claude auth login' in refused.text


def test_the_connection_takes_no_key_and_no_address(program, arena):
    for wrong in ({'api_key': 'x'}, {'base_url': 'https://example.test/v1'}):
        assert arena.post('/api/engines/test', {'engine': ENGINE | wrong}).status_code >= 400
    assert calls(program) == []


def test_the_program_never_starts_before_the_warning_is_accepted(program, arena):
    old = {'warning': '2026-01-01', 'at': 'x'}
    for engine in ({k: v for k, v in ENGINE.items() if k != 'risk_accepted'}, ENGINE | {'risk_accepted': old}):
        refused = arena.post('/api/engines/test', {'engine': engine})
        assert refused.status_code >= 400 and 'accept the warning' in refused.text
        with pytest.raises(ValueError, match='accept the warning'):
            ClaudeAdapter().stream(engine, {'model': 'sonnet', 'messages': []})
    assert arena.post('/api/engines/test', {'engine': ENGINE | {'risk_accepted': True}}).status_code >= 400
    assert calls(program) == []


def test_only_the_owner_uses_the_plan_of_the_owner(program):
    for role, allowed in (('owner', True), ('member', False), ('viewer', False)):
        marker = CURRENT.set(Principal('someone', role))
        try:
            if allowed:
                ClaudeAdapter.check(ENGINE)
            else:
                with pytest.raises(ValueError, match='only the owner'):
                    ClaudeAdapter().stream(ENGINE, {'model': 'sonnet', 'messages': []})
        finally:
            CURRENT.reset(marker)
    assert calls(program) == []


def test_it_counts_as_a_cloud_service_and_takes_text_only():
    assert local_engine_reason(ENGINE)
    assert local_engine_reason({'kind': 'gemini', 'base_url': 'https://generativelanguage.googleapis.com/v1beta/openai'})
    with pytest.raises(ValueError, match='picture'):
        text_messages([{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'data:x'}}]}])


@pytest.mark.e2e
def test_connect_and_chat(program, arena, page):
    from test_provider_setup import go
    from test_regressions_e2e import finished, generate
    go(page, 'settings', 'connections')
    page.locator('#engAdd').click()
    card = page.locator('#engConnect .onboarding')
    card.get_by_role('button', name='Use an API key').click()
    card.locator('.ob-kind').select_option('gemini')
    expect(card.locator('.ob-key')).to_be_visible()
    card.locator('.ob-kind').select_option('claude')
    expect(card.locator('.ob-key')).to_be_hidden()
    expect(card.locator('.ob-url')).to_be_hidden()
    expect(card).to_contain_text('with your own Claude plan')
    warning = card.locator('.claude-warning')
    expect(warning).to_contain_text('at risk')
    warning.get_by_role('button', name='Use an API key instead').click()
    expect(card.locator('.ob-kind')).to_have_value('anthropic')
    expect(warning).to_be_hidden()
    expect(card.locator('.ob-key')).to_be_visible()
    card.locator('.ob-kind').select_option('claude')
    card.locator('.ob-connect').click()
    expect(card.locator('.ob-error')).to_contain_text('Tick the box')
    assert calls(program) == []
    if shot := os.environ.get('CLAUDE_SHOT'):
        card.screenshot(path=shot)
    card.locator('.claude-accept').check()
    card.locator('.ob-connect').click()
    card.locator('.ob-model').select_option('sonnet')
    card.locator('.ob-connect').click()
    expect(page.locator('#notice')).to_contain_text('is connected')
    assert all(c['args'] == ['auth', 'status'] for c in calls(program))  # connecting costs nothing
    saved = next(e for e in arena.get('/api/config').json()['engines'] if e['kind'] == 'claude')
    assert saved['risk_accepted']['warning'] == ClaudeAdapter.WARNING and saved['risk_accepted']['at'].startswith('20')
    page.locator('#engList').get_by_role('button', name='New chat').last.click()
    generate(page, 'Hello')
    finished(page)
    expect(page.locator('.msg.asst')).to_contain_text('Claude fixture answer')
    asked = calls(program)[-1]
    assert not asked['key'] and asked['args'][asked['args'].index('--tools') + 1] == ''


@pytest.mark.e2e
def test_an_older_connection_asks_in_the_edit_window(program, arena, page):
    from test_provider_setup import go
    config = arena.get('/api/config').json()
    config.pop('showcase_available', None)
    config['engines'].append({k: v for k, v in ENGINE.items() if k != 'risk_accepted'} | {'model': 'sonnet'})
    assert arena.put('/api/config', config).status_code == 200
    page.reload()
    go(page, 'settings', 'connections')
    page.wait_for_function("cfg?.engines.some(e => e.kind === 'claude')")
    page.evaluate("editConnection(cfg.engines.find(e => e.kind === 'claude'))")
    box = page.locator('dialog[open]')
    box.get_by_role('button', name='Save').click()
    expect(box).to_contain_text('Tick the box')
    box.locator('.claude-accept').check()
    box.get_by_role('button', name='Save').click()
    expect(box).to_have_count(0)
    saved = next(e for e in arena.get('/api/config').json()['engines'] if e['kind'] == 'claude')
    assert saved['risk_accepted']['warning'] == ClaudeAdapter.WARNING
    assert calls(program) == [] or all(c['args'] == ['auth', 'status'] for c in calls(program))
