"""Key setup must work with the real production credential-storage policy."""
import json
import os
from pathlib import Path

import pytest
from playwright.sync_api import expect

from conftest import Arena, ROOT, go

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


@pytest.fixture
def arena(tmp_path, engine):
    data = tmp_path / 'production-data'
    data.mkdir()
    config = {'engines': [{'id': 'local', 'name': 'HTTP fixture', 'kind': 'openai', 'base_url': engine.url, 'model': 'fixture-model'}], 'mcp_servers': [], 'web_search': {'provider': 'duckduckgo'}}
    (data / 'config.json').write_text(json.dumps(config))
    app = Arena(Path(os.environ.get('ARENA_TEST_ROOT', ROOT)), data, engine, test_mode=False)
    try:
        app.start()
        yield app
    finally:
        app.stop()


def open_claude(page, engine):
    go(page, 'settings', 'connections')
    page.locator('#engAdd').click()
    card = page.locator('#engConnect .onboarding')
    card.get_by_role('button', name='Use an API key').click()
    card.locator('.ob-kind').select_option('anthropic')
    card.get_by_text('More options', exact=True).click()
    card.locator('.ob-url').fill(engine.url)
    card.locator('.ob-key').fill('private-claude-fixture-key')
    card.locator('.ob-connect').click()  # a server found on this computer has a Connect button too
    return card


@pytest.mark.parametrize('width', [390, 1280])
def test_create_vault_and_continue_provider_connection(page, arena, engine, width):
    page.set_viewport_size({'width': width, 'height': 900})
    card = open_claude(page, engine)
    vault = page.get_by_role('dialog', name='Set a password', exact=True)
    expect(vault).to_be_visible()
    expect(vault).to_contain_text('API key')
    vault.locator('[name=username]').fill('fixture-owner')
    vault.locator('[name=password]').fill('private-fixture-vault-password')
    vault.get_by_role('button', name='Set password', exact=True).click()
    expect(vault).to_have_count(0)
    expect(card.locator('.ob-model')).to_be_visible()
    expect(card.locator('.ob-key')).to_have_value('private-claude-fixture-key')
    card.locator('.ob-model').select_option('fixture-vision')
    assert len(page.request.get(arena.url + '/api/config').json()['engines']) == 1
    card.locator('.ob-connect').click()
    expect(page.locator('#notice')).to_contain_text('is connected')  # saved, and still in the settings
    page.locator('#engList').get_by_role('button', name='New chat').last.click()
    expect(page.locator('#prompt')).to_be_focused()
    saved = page.request.get(arena.url + '/api/config').json()['engines']
    assert saved[-1]['kind'] == 'anthropic' and saved[-1]['model'] == 'fixture-vision'
    assert saved[-1]['api_key_configured']
    contents = (arena.data / 'config.json').read_text()
    assert json.loads(contents)['_arena_vault'] == 1
    assert 'private-claude-fixture-key' not in contents
    assert 'private-fixture-vault-password' not in contents


def test_cancelling_vault_keeps_provider_details_and_does_not_save(page, arena, engine):
    card = open_claude(page, engine)
    vault = page.get_by_role('dialog', name='Set a password', exact=True)
    expect(vault).to_be_visible()
    vault.get_by_role('button', name='Cancel', exact=True).click()
    expect(vault).to_have_count(0)
    expect(card.locator('.ob-key')).to_have_value('private-claude-fixture-key')
    expect(card.locator('.ob-url')).to_have_value(engine.url)
    expect(card.locator('.ob-connect')).to_be_enabled()
    assert not arena.get('/api/auth/status').json()['configured']
    assert len(arena.get('/api/config').json()['engines']) == 1
    assert not any(r['authorization'] == 'Bearer private-claude-fixture-key' for r in engine.model_requests)
