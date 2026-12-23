"""Controls of the Add-ins sub pages, the Setup helper and the accounts that the other files do not press."""
import httpx
import pytest
from playwright.sync_api import expect

from conftest import go

pytestmark = [pytest.mark.e2e, pytest.mark.critical]
PASSWORD = 'features page test password'


@pytest.fixture
def owner(page, arena):
    with httpx.Client(base_url=arena.url, trust_env=False, timeout=30) as client:
        made = client.post('/api/auth/setup', json={'username': 'owner', 'password': PASSWORD})
        assert made.status_code == 200
        client.headers['X-Arena-CSRF'] = made.json()['csrf']
        page.context.add_cookies([{'name': 'arena_session', 'value': client.cookies['arena_session'], 'url': arena.url}])
        page.goto(arena.url)
        yield client


def test_web_search_shows_the_fields_of_the_chosen_service(page, arena, owner):
    go(page, 'addins')
    page.locator('#addinTools').get_by_role('article', name='Web search').get_by_role('button', name='Change').click()
    dialog = page.get_by_role('dialog', name='Web search')
    address, key = dialog.get_by_label('Address'), dialog.get_by_label('API key')
    expect(address).to_be_hidden()
    expect(key).to_be_hidden()
    dialog.get_by_label('Search with').select_option('searxng')
    expect(address).to_be_visible()
    expect(key).to_be_hidden()
    dialog.get_by_label('Search with').select_option('tavily')
    expect(address).to_be_hidden()
    key.fill('search-secret')
    dialog.get_by_role('button', name='Save').click()
    expect(dialog).to_be_hidden()
    saved = owner.get('/api/config')
    assert saved.json()['web_search']['provider'] == 'tavily' and 'search-secret' not in saved.text


def test_a_schedule_runs_pauses_changes_and_goes(page, arena, owner):
    made = owner.post('/api/schedules', json={'name': 'Morning', 'engine_id': 'fixture', 'model': 'fixture-model', 'prompt': 'Say hello',
                                              'interval_minutes': 60, 'max_tokens': 64, 'enabled': False})
    assert made.status_code in (200, 201), made.text
    page.goto(arena.url + '/?view=addins&section=schedules')
    card = page.locator('#schedulesPage').get_by_role('article', name='Morning')
    expect(card).to_contain_text('Paused')
    card.get_by_role('switch').check()
    expect(card).to_contain_text('Next run')
    card.get_by_role('switch').uncheck()
    expect(card).to_contain_text('Paused')
    card.get_by_role('button', name='Run now').click()
    expect(card.get_by_role('button', name='Open the last result')).to_be_visible(timeout=20000)
    card.get_by_role('button', name='More for Morning').click()
    page.get_by_role('menuitem', name='Edit').click()
    dialog = page.locator('dialog[open]')
    dialog.get_by_label('Repeat every', exact=True).fill('2')
    dialog.get_by_role('button', name='Save').click()
    expect(card).to_contain_text('2 hours')
    card.get_by_role('button', name='Open the last result').click()
    expect(page.locator('.msg.asst').first).to_contain_text('Say hello')
    page.go_back()
    card.get_by_role('button', name='More for Morning').click()
    page.get_by_role('menuitem', name='Delete').click()
    page.get_by_role('alertdialog', name='Delete Morning?').get_by_role('button', name='Delete schedule').click()
    expect(card).to_have_count(0)
    assert owner.get('/api/schedules').json()['items'] == []


def test_the_setup_helper_stops_and_asks_before_it_starts_a_program(page, arena):
    config = arena.get('/api/config').json()
    config['engines'].append({'id': 'helper', 'name': 'Helper', 'base_url': 'mock', 'model': 'script:setup-on'})
    assert arena.put('/api/config', config).status_code == 200
    page.reload()
    go(page, 'addins')
    page.locator('#extrasList').get_by_role('article', name='Setup helper').get_by_role('button', name='Open').click()

    def ask(model, text):
        page.locator('#setupModel').select_option('m:helper|script:setup-on')
        if model != 'script:setup-on':
            page.locator('#setupModel optgroup[label="Helper"] option', has_text='Another model name').evaluate('option => { option.selected = true; option.parentNode.parentNode.dispatchEvent(new Event("change", {bubbles: true})); }')
            page.locator('#aiSetup').get_by_label('Model name').fill(model)
        page.locator('#setupPrompt').fill(text)
        page.locator('#setupSend').click()
    ask('script:slow', 'A slow answer')
    page.locator('#setupStop').click()
    expect(page.locator('#setupStatus')).to_have_text('Stopped')
    expect(page.locator('#setupPrompt')).to_have_value('A slow answer')  # can be sent again

    ask('script:setup-on', 'Add the example and start it')
    expect(page.locator('#setupApply')).to_be_enabled(timeout=20000)
    trust = page.locator('#aiSetup').get_by_label('I trust this program')
    expect(trust).not_to_be_checked()
    page.locator('#setupApply').click()
    expect(page.locator('#setupStatus')).to_contain_text('I trust this program')
    assert arena.get('/api/config').json()['mcp_servers'] == []
    trust.check()
    page.locator('#setupDiscard').click()
    expect(page.locator('#setupApply')).to_be_disabled()
    assert arena.get('/api/config').json()['mcp_servers'] == []


def test_an_account_is_switched_off_after_a_question(page, arena, owner):
    made = owner.post('/api/team/users', json={'username': 'alice', 'password': PASSWORD, 'engine_ids': ['fixture'], 'profile_ids': [], 'max_tokens': 64})
    assert made.status_code == 201
    page.goto(arena.url + '/?view=settings&section=privacy')
    page.get_by_role('button', name='Switch off alice').click()
    page.get_by_role('alertdialog', name='Switch off alice?').get_by_role('button', name='Cancel').click()
    assert not owner.get('/api/team/users').json()['users'][0]['disabled']
    page.get_by_role('button', name='Switch off alice').click()
    page.get_by_role('alertdialog', name='Switch off alice?').get_by_role('button', name='Switch off account').click()
    expect(page.get_by_role('button', name='Switch off alice')).to_have_count(0)
    assert owner.get('/api/team/users').json()['users'][0]['disabled']


def test_who_chooses_the_next_speaker(page, arena, owner):
    page.goto(arena.url + '/?view=addins&section=coding')
    card = page.get_by_role('region', name='Who chooses the next speaker')
    expect(card.get_by_label('Environment variable with the Jev key')).to_be_hidden()
    card.get_by_label('Chosen by').select_option('jev')
    expect(card.get_by_label('Environment variable with the Jev key')).to_be_visible()  # chosen by hand only; not saved here
    card.get_by_label('Chosen by').select_option('openai')
    expect(card.get_by_label('Model', exact=True)).to_be_visible()
    card.get_by_label('Chosen by').select_option('rules')
    card.get_by_role('button', name='Save').click()
    expect(card).to_contain_text('Saved.')
    assert owner.get('/api/moderator').json()['backend'] == 'rules'


def test_coding_tools_ask_for_a_password_before_anything_is_saved(page, arena):
    arena.test_mode = False  # as installed: keys need the password vault
    arena.restart()
    page.goto(arena.url + '/?view=addins&section=coding')
    card = page.get_by_role('region', name='Who chooses the next speaker')
    card.get_by_role('button', name='Save').click()
    page.locator('dialog[open]').get_by_label('Password').wait_for()
    page.keyboard.press('Escape')
    expect(card).to_contain_text('Set a password first.')


def test_the_passages_of_a_document_can_be_chosen_by_label(page, arena):
    page.route('**/api/documents/labelled', lambda route: route.fulfill(json={'id': 'labelled', 'name': 'two.md', 'size': 20, 'pages': None, 'passages': [
        {'index': 0, 'text': 'First text', 'category': 'earnings', 'fields': {}, 'confidence': None, 'page': None},
        {'index': 1, 'text': 'Second text', 'category': 'macro', 'fields': {}, 'confidence': None, 'page': None}]}))
    page.route('**/api/documents', lambda route: route.fulfill(json={'documents': [{'id': 'labelled', 'name': 'two.md', 'size': 20, 'pages': None, 'passages': 2}]}))
    page.goto(arena.url + '/?view=library')
    page.locator('#libraryPanel').get_by_role('button', name='two.md').first.click()
    passages = page.locator('#documentPassages article')
    expect(passages).to_have_count(2)
    page.get_by_label('Label', exact=True).select_option('macro')
    expect(passages).to_have_count(1)
    expect(passages).to_contain_text('Second text')
