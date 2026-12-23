"""First run is decided by engine health, not by an empty engine list; Send never stays silently disabled."""
import pytest
from playwright.sync_api import expect

from test_backend import chat_events

pytestmark = pytest.mark.e2e


def offline_defaults(arena):
    config = arena.get('/api/config').json()
    config['engines'] = [
        {'id': 'tqllm-local', 'name': 'TQLLM tqserve', 'kind': 'tqllm', 'base_url': 'http://127.0.0.1:9/v1', 'model': ''},
        {'id': 'llamacpp', 'name': 'llama.cpp', 'kind': 'llama.cpp', 'base_url': 'http://127.0.0.1:9/v1', 'model': ''},
    ]
    config['ui']['panes'] = [{'engine': 'tqllm-local', 'model': '', 'params': {}}]
    assert arena.put('/api/config', config).status_code == 200


def fresh(page):
    page.evaluate("sessionStorage.setItem('tqa.test.fresh', '1'); localStorage.clear()")
    page.reload()
    page.locator('.pane').first.wait_for()


@pytest.mark.parametrize('width', [1440, 390])
def test_first_run_offline_defaults(page, arena, width):
    offline_defaults(arena)
    page.set_viewport_size({'width': width, 'height': 900 if width > 800 else 844})
    fresh(page)
    first = page.locator('.pane').first
    expect(first.locator('.onboarding')).to_contain_text('No model server found at the usual addresses.')
    expect(first.locator('.eng-down')).to_be_hidden()
    send = page.locator('#send')
    expect(send).to_be_enabled()
    expect(page.locator('#prompt')).to_have_attribute('placeholder', 'Connect a model to start')
    page.locator('#prompt').fill('hello')
    send.click()
    expect(page.locator('#notice')).to_contain_text('Connect a model to start')
    expect(page.locator('#prompt')).to_have_value('hello')
    expect(page.locator('.onboarding').get_by_role('button', name='Enter an address')).to_be_focused()
    page.keyboard.press('Enter')
    expect(page.locator('.onboarding .ob-url')).to_be_focused()


def test_existing_user_with_engines_down_gets_the_window_error(page, arena):
    chat_events(arena, 'earlier chat')
    offline_defaults(arena)
    fresh(page)
    first = page.locator('.pane').first
    expect(first.locator('.eng-down')).to_be_visible()
    expect(first.locator('.onboarding')).to_have_count(0)
    expect(page.locator('#prompt')).to_have_attribute('placeholder', 'Connect a model to start')
    page.locator('#prompt').fill('hello')
    expect(page.locator('#send')).to_be_enabled()
    page.locator('#send').click()
    expect(page.locator('#notice')).to_have_text('Your draft is kept. Try the connection again or choose another model.')
    expect(page.locator('#prompt')).to_have_value('hello')


def test_offline_engines_are_listed_under_offline(page, arena):
    chat_events(arena, 'earlier chat')
    config = arena.get('/api/config').json()
    config['engines'].append({'id': 'down', 'name': 'Down engine', 'kind': 'llama.cpp', 'base_url': 'http://127.0.0.1:9/v1', 'model': ''})
    assert arena.put('/api/config', config).status_code == 200
    fresh(page)
    page.locator('#composerModel').click()
    page.get_by_role('menuitem', name='More models').click()
    expect(page.locator('#modelPickerConnection optgroup[label="Not reachable"] option[value="down"]')).to_be_attached()


@pytest.mark.parametrize('width', [1440, 390])
def test_pane_error_single_actionable(page, arena, width):
    chat_events(arena, 'earlier chat')
    config = arena.get('/api/config').json()
    config['engines'].append({'id': 'down', 'name': 'Down engine', 'kind': 'llama.cpp', 'base_url': 'http://127.0.0.1:9/v1', 'model': ''})
    config['ui']['panes'] = [{'engine': 'down', 'model': '', 'params': {}}]
    assert arena.put('/api/config', config).status_code == 200
    page.set_viewport_size({'width': width, 'height': 900 if width > 800 else 844})
    page.evaluate("sessionStorage.setItem('tqa.test.fresh', '1'); localStorage.clear(); localStorage.setItem('tqa.mode', 'advanced')")
    page.reload()
    first = page.locator('.pane').first
    first.locator('.eng').select_option('down')
    alert = first.locator('[role=alert]:visible')
    expect(alert).to_have_count(1)
    expect(alert).to_contain_text('Down engine did not answer at http://127.0.0.1:9/v1. Is it running?')
    text = alert.locator('.down-msg').inner_text()
    assert 'Error' not in text and 'attempts failed' not in text  # the original words stay under Details
    for name in ('Try again', 'Choose another model', 'Connection settings'):
        expect(alert.get_by_role('button', name=name)).to_be_visible()
    expect(alert.locator('summary', has_text='Details')).to_be_visible()
    page.evaluate('setCount(3)')
    expect(page.locator('.pane')).to_have_count(3)
    for i in (1, 2):
        expect(page.locator('.pane').nth(i).locator('[role=alert]:visible')).to_have_count(0)
        assert page.evaluate(f'panes[{i}].engine') != 'down'
    page.locator('#prompt').fill('hello there')
    page.locator('#send').click()
    expect(first.locator('.msg .no-answer')).to_contain_text('No answer: the connection is offline.')
    expect(first.locator('[role=alert]:visible')).to_have_count(1)
    expect(first.locator('.msg .err')).to_have_count(0)
    alert.get_by_role('button', name='Connection settings').click()
    expect(page.locator('#settings-connections, [data-settings=connections]').first).to_be_visible()
    expect(page.locator('#engList [data-engine=down] .status')).to_have_text('Not reachable')
