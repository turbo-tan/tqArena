"""First-run setup: every empty state names the missing step (engine, then profile, then agents) and links to it."""
import re

import pytest
from playwright.sync_api import expect

from test_first_run_e2e import fresh, offline_defaults

pytestmark = pytest.mark.e2e


def test_engine_dot_clears_after_quick_connect(page, arena, engine):
    offline_defaults(arena)
    fresh(page)
    first = page.locator('.pane').first
    expect(first.locator('.dot')).to_have_class(re.compile(r'\berr\b'))
    card = first.locator('.onboarding')
    card.get_by_role('button', name='Enter an address').click()
    card.locator('.ob-url').fill(engine.url.removesuffix('/v1'))
    card.get_by_role('button', name='Connect', exact=True).click()
    card.get_by_role('button', name='Start chatting').click()
    expect(card).to_have_count(0)
    expect(first.locator('.welcome-status')).to_contain_text('Ready')
    expect(first.locator('.dot')).not_to_have_class(re.compile(r'\berr\b'))
    page.locator('#prompt').fill('HTTP_ERROR')
    page.locator('#send').click()
    expect(first.locator('.dot')).to_have_class(re.compile(r'\berr\b'))
    page.evaluate('refreshEngineStatus(true)')
    page.wait_for_timeout(500)
    expect(first.locator('.dot')).to_have_class(re.compile(r'\berr\b'))  # a failed run stays red


@pytest.mark.critical
@pytest.mark.parametrize('width', [1440, 390])
def test_empty_room_adds_a_person(page, arena, width):
    page.set_viewport_size({'width': width, 'height': 900 if width > 800 else 844})
    config = arena.get('/api/config').json()
    config['engines'].insert(0, {'id': 'tqllm-local', 'name': 'TQLLM tqserve', 'kind': 'tqllm', 'base_url': 'http://127.0.0.1:9/v1', 'model': ''})
    assert arena.put('/api/config', config).status_code == 200
    rid = arena.post('/api/rooms', {}).json()['id']
    held = []
    page.route('**/api/engines/status*', lambda route: held.append(route))  # which connections answer is not known yet when the dialog opens
    page.goto(arena.url + '/?room=' + rid)
    start = page.locator('#roomStart')
    expect(start).to_contain_text('No one is in this room yet')
    start.get_by_role('button', name='Add person').click()
    dialog = page.get_by_role('dialog', name='Add a person')
    expect(dialog).to_be_visible()
    assert held
    page.unroute('**/api/engines/status*')  # lets the held requests go on
    model = dialog.get_by_role('combobox', name='Model')
    expect(model.locator('optgroup').first).to_have_attribute('label', 'Controlled HTTP fixture (not a model)')  # one that answers comes first
    expect(model).to_have_value('m:fixture|fixture-model')
    dialog.get_by_label('Name', exact=True).fill('Writer')
    dialog.get_by_role('button', name='Add person').click()  # no profile has to be made first
    expect(start).to_be_hidden()
    expect(page.locator('#roomMembers')).to_contain_text('@writer')
    profile, = arena.get('/api/profiles').json()['profiles']
    assert (profile['engine'], profile['model'], profile['name']) == ('fixture', 'fixture-model', 'Writer')


@pytest.mark.critical
def test_empty_room_without_engine_sends_you_to_connect(page, arena):
    offline_defaults(arena)
    rid = arena.post('/api/rooms', {}).json()['id']
    page.goto(arena.url + '/?room=' + rid)
    start = page.locator('#roomStart')
    expect(start).to_contain_text('No model is connected yet')
    start.get_by_role('button', name='Connect a model').click()
    expect(page.locator('#roomView')).to_be_hidden()
    expect(page.locator('.onboarding:visible')).to_contain_text('No other model server found at the usual addresses.')


@pytest.mark.critical
def test_tasks_without_agents_point_to_agents(page, arena):
    page.goto(arena.url + '/loom')
    expect(page.get_by_role('tab', name='Tasks')).to_have_attribute('aria-selected', 'true')
    expect(page.locator('#view')).to_contain_text('Add an agent first')
    page.get_by_role('button', name='Add an agent').click()
    expect(page.locator('#tab-agents')).to_have_attribute('aria-selected', 'true')
    page.get_by_role('button', name='Add an agent').click()
    page.get_by_role('radio', name='Claude Code').click()
    expect(page.locator('.wizard')).not_to_contain_text('null')


def test_task_without_local_model_agent_offers_no_dispatch(page, arena):
    rid = arena.post('/api/rooms', {}).json()['id']
    needs = {'resource': 'gpu', 'machine': '.20', 'hours': 1}
    assert arena.put(f'/api/rooms/{rid}/task', {'title': 'Build it', 'goal': 'builds', 'needs': needs}).status_code == 200
    page.goto(arena.url + '/loom')
    page.get_by_role('button', name=re.compile('Build it')).click()
    expect(page.locator('#view')).to_contain_text('gpu on .20 for 1 h')
    expect(page.get_by_role('button', name='Give it to a free worker')).to_have_count(0)
    page.get_by_role('button', name='Add an agent').click()
    expect(page.locator('#tab-agents')).to_have_attribute('aria-selected', 'true')
