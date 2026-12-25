"""Quick connection uses actual model discovery and disposable saved settings."""
import os
from pathlib import Path

import pytest
from playwright.sync_api import expect

from conftest import go

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


@pytest.mark.parametrize('width', [320, 390, 1280])
def test_connect_from_plain_address_and_chat(page, arena, engine, width):
    config = arena.get('/api/config').json()
    arena.put('/api/config', {**config, 'engines': []})
    page.set_viewport_size({'width': width, 'height': 900})
    page.reload()
    card = page.locator('.onboarding')
    card.get_by_role('button', name='Enter an address').click()
    expect(card.locator('.ob-url')).to_be_focused()
    expect(card.locator('.ob-name')).to_be_hidden()
    expect(card.locator('.ob-key')).to_be_hidden()
    card.locator('.ob-url').fill(engine.url.removeprefix('http://').removesuffix('/v1'))
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    button = card.locator('.ob-connect').bounding_box()
    assert button['height'] >= (44 if width <= 800 else 36) and button['y'] + button['height'] <= 900
    out = Path(os.environ.get('ARENA_TEST_ARTIFACTS', 'test-results'))
    out.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(out / f'quick-connect-{width}.png'))
    card.locator('.ob-url').press('Enter')
    expect(card.locator('.ob-model')).to_be_focused()
    assert arena.get('/api/config').json()['engines'] == []
    assert not engine.requests
    card.locator('.ob-model').select_option('fixture-vision')
    assert arena.get('/api/config').json()['engines'] == []
    page.screenshot(path=str(out / f'connection-model-{width}.png'))
    card.get_by_role('button', name='Start chatting').click()
    expect(card).to_have_count(0)
    engines = arena.get('/api/config').json()['engines']
    assert len(engines) == 1
    assert engines[0]['base_url'] == engine.url
    assert engines[0]['model'] == 'fixture-vision'
    expect(page.locator('.pane .model')).to_have_value('fixture-vision')
    from test_regressions_e2e import generate, finished
    generate(page, 'Hello from quick connect')
    finished(page)
    assert engine.requests[-1]['body']['model'] == 'fixture-vision'
    page.reload()
    expect(page.locator('.onboarding')).to_have_count(0)
    expect(page.locator('.msg.asst')).to_contain_text('Hello from quick connect')


@pytest.mark.parametrize('width', [320, 390, 1280])
def test_a_press_counts_while_the_search_for_servers_ends(page, arena, width):
    """The result of the search moves the buttons. It has to wait for a finger or a mouse button that is down."""
    config = arena.get('/api/config').json()
    arena.put('/api/config', {**config, 'engines': []})
    page.set_viewport_size({'width': width, 'height': 900})
    held = []
    page.route('**/api/setup/discovery*', lambda route: held.append(route))
    with page.expect_request('**/api/setup/discovery*'):
        page.reload()
    card = page.locator('.onboarding')
    button = card.get_by_role('button', name='Enter an address')
    button.hover()
    page.mouse.down()
    with page.expect_response('**/api/setup/discovery*'):
        held.pop().continue_()
    page.evaluate('new Promise(done => setTimeout(done, 300))')  # a person presses this long
    page.mouse.up()
    expect(card.locator('.ob-url')).to_be_focused()
    expect(card).to_contain_text('No model server found at the usual addresses.')


def test_add_engine_with_key_preserves_existing_engine(page, arena, engine):
    original = arena.get('/api/config').json()['engines'][0]
    go(page, 'settings', 'connections')
    page.locator('#engAdd').click()
    card = page.locator('#engConnect .onboarding')
    card.get_by_role('button', name='Enter an address').click()
    card.get_by_text('More options', exact=True).click()
    card.locator('.ob-kind').select_option('openai')
    card.locator('.ob-url').fill(engine.url + '/chat/completions')
    card.locator('.ob-key').fill('new-fixture-key')
    card.locator('.ob-name').fill('Second model')
    card.locator('.ob-connect').click()
    expect(card.locator('.ob-model')).to_be_visible()
    card.locator('.ob-connect').click()
    expect(page.locator('#notice')).to_contain_text('is connected')  # saved, and still in the settings
    page.locator('#engList').get_by_role('button', name='New chat').last.click()
    expect(page.locator('#prompt')).to_be_focused()
    expect(page.locator('#dEngines')).not_to_be_visible()
    config = arena.get('/api/config').json()
    assert len(config['engines']) == 2
    assert config['engines'][0] == original
    added = config['engines'][1]
    assert added['base_url'] == engine.url
    assert added['name'] == 'Second model'
    assert added['api_key_configured']
    assert 'new-fixture-key' not in str(config)
    expect(page.locator('.pane .eng')).to_have_value(added['id'])
    from test_regressions_e2e import generate, finished
    generate(page, 'Use the new connection')
    finished(page)
    assert engine.requests[-1]['authorization'] == 'Bearer new-fixture-key'


def test_empty_model_list_can_be_retried_without_saving(page, arena, engine):
    config = arena.get('/api/config').json()
    arena.put('/api/config', {**config, 'engines': []})
    page.reload()
    card = page.locator('.onboarding')
    card.get_by_role('button', name='Enter an address').click()
    card.locator('.ob-url').fill(engine.url.replace('/v1', '/empty-models/v1'))
    card.locator('.ob-connect').click()
    expect(card.locator('.ob-error')).to_contain_text('has no model')
    assert arena.get('/api/config').json()['engines'] == []
    expect(card.locator('.ob-connect')).to_be_enabled()
    card.locator('.ob-url').fill(engine.url)
    expect(card.locator('.ob-error')).to_be_hidden()
    card.locator('.ob-connect').click()
    expect(card.locator('.ob-model')).to_be_visible()
    # Another address starts over: the models of the first one are gone.
    card.locator('.ob-url').fill(engine.url.replace('/v1', '/empty-models/v1'))
    expect(card.locator('.ob-model')).to_be_hidden()
    card.locator('.ob-connect').click()
    expect(card.locator('.ob-error')).to_contain_text('has no model')
    assert arena.get('/api/config').json()['engines'] == []
    card.locator('.ob-url').fill(engine.url)
    card.locator('.ob-connect').click()
    card.get_by_role('button', name='Start chatting').click()
    expect(card).to_have_count(0)
    assert len(arena.get('/api/config').json()['engines']) == 1
