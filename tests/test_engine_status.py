"""Engine reachability: /api/engines/status and the pane banner for an engine that does not answer."""
import json
import pytest
from playwright.sync_api import expect

from conftest import free_port
from test_backend import chat_events


def with_dead_engine(arena, only=False):
    cfg = json.loads((arena.data / 'config.json').read_text())
    dead = {'id': 'dead', 'name': 'Dead engine', 'kind': 'openai', 'base_url': f'http://127.0.0.1:{free_port()}/v1', 'model': 'm', 'api_key': 'dead-secret'}
    cfg['engines'] = [dead] if only else cfg['engines'] + [dead]
    if only:
        cfg['ui']['panes'] = [{'engine': 'dead', 'model': '', 'params': {'temperature': .6, 'max_tokens': 2048}}]
    (arena.data / 'config.json').write_text(json.dumps(cfg))
    arena.restart()


def test_engine_status_reports_live_and_dead(arena):
    with_dead_engine(arena)
    s = arena.get('/api/engines/status').json()['engines']
    assert s['fixture']['ok'] is True and s['fixture']['models'] >= 1
    assert s['dead']['ok'] is False and s['dead']['error']
    body = json.dumps(s)
    assert 'fixture-secret' not in body and 'dead-secret' not in body


@pytest.mark.e2e
def test_dead_engine_shows_banner_and_send_says_why(page, arena):
    chat_events(arena, 'earlier chat')
    with_dead_engine(arena, only=True)
    page.reload()
    pane = page.locator('.pane').first
    banner = pane.locator('.eng-down')
    expect(banner).to_be_visible()
    expect(banner).to_contain_text('Dead engine')
    page.locator('#prompt').fill('hello')
    expect(page.locator('#send')).to_be_enabled()
    page.locator('#send').click()
    expect(page.locator('#notice')).to_contain_text('Try the connection again or choose another model')
    expect(page.locator('#prompt')).to_have_value('hello')
    expect(page.locator('.eng optgroup[label="Not reachable"] option[value="dead"]').first).to_be_attached()


@pytest.mark.e2e
def test_retry_clears_banner_when_engine_answers(page, arena):
    chat_events(arena, 'earlier chat')
    cfg = json.loads((arena.data / 'config.json').read_text())
    real = cfg['engines'][0]['base_url']
    cfg['engines'][0]['base_url'] = f'http://127.0.0.1:{free_port()}/v1'
    (arena.data / 'config.json').write_text(json.dumps(cfg))
    arena.restart()
    page.reload()
    banner = page.locator('.pane').first.locator('.eng-down')
    expect(banner).to_be_visible()
    cfg['engines'][0]['base_url'] = real
    (arena.data / 'config.json').write_text(json.dumps(cfg))
    arena.restart()
    banner.locator('button.retry').click()
    expect(banner).to_be_hidden()
    page.locator('#prompt').fill('hello')
    expect(page.locator('#send')).to_be_enabled()
