"""A new browser starts with the simple chat; Expert controls shows every control; the choice persists."""
import re
import pytest
from playwright.sync_api import expect

from conftest import compare_action, go
from test_regressions_e2e import finished, generate

pytestmark = pytest.mark.e2e


def fresh(page):
    page.evaluate("sessionStorage.setItem('tqa.test.fresh', '1'); localStorage.removeItem('tqa.mode'); localStorage.removeItem('tqa.ui.v2')")
    page.reload()
    page.locator('.pane').first.wait_for()


def show_full_controls(page):
    go(page, 'settings', 'chat')
    page.get_by_role('switch', name='Expert controls', exact=True).check()
    go(page, 'chat')


@pytest.mark.critical
@pytest.mark.parametrize('width', [390, 1280])
def test_new_browser_starts_with_simple_chat(page, width):
    fresh(page)
    page.set_viewport_size({'width': width, 'height': 844})
    expect(page.locator('#chatTitle')).to_have_text('New chat')
    expect(page.locator('.pane-head').first).to_be_hidden()
    expect(page.locator('.pane .cfg').first).to_be_hidden()
    assert page.locator('header button:visible, header a:visible, header select:visible').count() <= 4
    assert page.locator('header').bounding_box()['height'] <= 58
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    if width < 800:
        toggle = page.get_by_role('button', name='Show sidebar')
        expect(toggle).to_have_attribute('aria-expanded', 'false')
        toggle.click()
    expect(page.locator('#sidebarNew')).to_be_visible()
    page.locator('#sidebarNew').click()
    expect(page.locator('#prompt')).to_be_focused()


def test_full_controls_persist(page):
    fresh(page)
    show_full_controls(page)
    expect(page.locator('body')).not_to_have_class(re.compile(r'\beasy\b'))
    for shown in ('#roomMode', '#bTools', '#loomMode', '.pane .cfg'):
        expect(page.locator(shown).first).to_be_visible()
    assert page.locator('header').bounding_box()['height'] <= 58
    page.reload()
    page.locator('.pane').first.wait_for()
    expect(page.locator('.pane .cfg').first).to_be_visible()
    go(page, 'settings', 'chat')
    expect(page.get_by_role('switch', name='Expert controls', exact=True)).to_be_checked()


def test_existing_browser_without_layout_choice_uses_simple_chat(page):
    page.evaluate("sessionStorage.setItem('tqa.test.fresh', '1'); localStorage.removeItem('tqa.mode'); localStorage.setItem('tqa.ui.v2', '{}')")
    page.reload()
    expect(page.locator('#chatTitle')).to_be_visible()


@pytest.mark.parametrize('width', [390])
def test_mode_switch_on_mobile(page, width):
    fresh(page)
    page.set_viewport_size({'width': width, 'height': 844})
    show_full_controls(page)
    expect(page.locator('body')).not_to_have_class(re.compile(r'\beasy\b'))
    page.locator('#moreMenuToggle').click()
    more = page.get_by_role('menuitemcheckbox', name='Expert controls')
    expect(more).to_have_attribute('aria-checked', 'true')
    more.click()
    expect(page.locator('body')).to_have_class(re.compile(r'\beasy\b'))
    expect(page.locator('#chatTitle')).to_be_visible()
    assert page.locator('header').bounding_box()['height'] <= 58


def test_secondary_actions_in_the_menus(page):
    page.locator('#moreMenuToggle').click()
    for label in ('Rename', 'Export', 'Turn into a Room', 'Show thinking', 'Delete chat'):
        expect(page.locator('#moreMenu').get_by_text(label, exact=False).first).to_be_visible()
    expect(page.locator('#moreMenu a[href="/benchmarks"]')).to_have_count(0)
    page.keyboard.press('Escape')
    page.locator('#compareToggle').click()
    items = page.locator('#compareMenu').get_by_role('menuitem')
    expect(items.filter(visible=True)).to_have_text([
        re.compile('^Compare with another model'), 'Add a window', re.compile('^Smart Compare')])
    page.keyboard.press('Escape')
    generate(page, 'HTML page')
    finished(page)
    page.locator('#compareToggle').click()  # there is an answer with a page in it to preview now
    expect(items.filter(has_text='Preview answers side by side')).to_be_visible()


def test_first_run_card_connects_an_engine(page, arena):
    config = arena.get('/api/config').json()
    url = config['engines'][0]['base_url']
    arena.put('/api/config', {**config, 'engines': []})
    page.reload()
    card = page.locator('.onboarding').first
    expect(card).to_be_visible()
    card.get_by_role('button', name='Enter an address').click()
    expect(card.locator('.ob-url')).to_have_attribute('placeholder', re.compile(r':\d+$'))  # the server suggests one
    card.locator('.ob-url').fill('http://127.0.0.1:9/v1')
    card.locator('.ob-connect').click()
    expect(card.locator('.ob-error')).to_have_text('Nothing answered at http://127.0.0.1:9/v1. Is the server running?')
    assert arena.get('/api/config').json()['engines'] == []  # nothing saved on a failed test
    card.locator('.ob-url').fill(url)
    card.get_by_text('More options', exact=True).click()
    card.locator('.ob-name').fill('My server')
    card.locator('.ob-connect').click()
    expect(card.locator('.ob-model')).to_be_focused()  # two models: one question
    assert arena.get('/api/config').json()['engines'] == []
    card.locator('.ob-connect').click()
    expect(page.locator('.onboarding')).to_have_count(0)
    engines = arena.get('/api/config').json()['engines']
    assert [e['name'] for e in engines] == ['My server'] and engines[0]['base_url'] == url
    expect(page.locator('.pane .eng').first).to_have_value(engines[0]['id'])


def test_mode_screenshots(page, arena, tmp_path):
    """Visual record of both modes and the first-run card (test-results/modes-*.png); asserts only that they render."""
    import os
    from pathlib import Path
    out = Path(os.environ.get('ARENA_TEST_ARTIFACTS', Path(__file__).resolve().parents[1] / 'test-results')); out.mkdir(parents=True, exist_ok=True)
    fresh(page)
    page.screenshot(path=str(out / 'simple-chat-1280.png'))
    page.set_viewport_size({'width': 390, 'height': 844})
    page.screenshot(path=str(out / 'simple-chat-390.png'))
    page.locator('#sidebarToggle').click()
    page.screenshot(path=str(out / 'simple-sidebar-390.png'))
    page.set_viewport_size({'width': 1280, 'height': 900})
    config = arena.get('/api/config').json()
    arena.put('/api/config', {**config, 'engines': []})
    page.reload()
    expect(page.locator('.onboarding').first).to_be_visible()
    page.screenshot(path=str(out / 'modes-first-run-1280.png'))


def test_one_connect_card_with_several_windows(page, arena):
    config = arena.get('/api/config').json()
    arena.put('/api/config', {**config, 'engines': []})
    page.reload()
    expect(page.locator('.onboarding')).to_have_count(1)
    compare_action(page, '#nseg button:has-text("2")')
    expect(page.locator('.pane')).to_have_count(2)
    expect(page.locator('.onboarding')).to_have_count(1)
    expect(page.locator('.pane').nth(1)).to_contain_text('Connect a model in the first window')


def test_switch_to_easy_keeps_the_room_open(page):
    page.locator('#roomMode').click()
    expect(page.locator('body')).to_have_class(re.compile(r'(^| )room-mode( |$)'))
    page.locator('#moreMenuToggle').click()
    page.get_by_role('menuitemcheckbox', name='Expert controls').click()
    expect(page.locator('body')).to_have_class(re.compile(r'(^| )easy( |$)'))
    expect(page.locator('#roomView')).to_be_visible()
    page.reload()
    expect(page.locator('#roomView')).to_be_visible()


@pytest.mark.parametrize('width', [1440, 390])
def test_room_reachable_easy(page, arena, width):
    promoted = arena.post('/api/rooms/promote', {
        'title': 'Design review',
        'members': [
            {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Planner'},
            {'engine': 'fixture', 'model': 'fixture-vision', 'name': 'Critic'},
        ],
    })
    assert promoted.status_code == 200
    rid = promoted.json()['id']
    fresh(page)
    page.set_viewport_size({'width': width, 'height': 900 if width > 800 else 844})
    expect(page.locator('body')).to_have_class(re.compile(r'(^| )easy( |$)'))
    go(page, 'room')  # one press, also in the simple view
    if width < 800:
        page.locator('#sidebarToggle').click()
    item = page.locator('#sidebarChats .side-open', has_text='Design review')
    expect(item).to_contain_text('@planner @critic')
    item.click()
    expect(page.locator('#roomView')).to_be_visible()
    expect(page.locator('#roomMembers')).to_contain_text('@planner')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.goto(arena.url + '/?room=' + rid)
    expect(page.locator('#roomView')).to_be_visible()
    expect(page.locator('body')).to_have_class(re.compile(r'(^| )easy( |$)'))
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
