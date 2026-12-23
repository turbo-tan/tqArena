"""The frame around every place: sidebar, addresses, Back, focus, sizes, and what an old browser had saved."""
import json
import re

import pytest
from playwright.sync_api import expect

from conftest import compare_action, go, show_sidebar

pytestmark = pytest.mark.e2e

# place: what shows that it is open
PLACES = {
    'chat': '#prompt', 'room': '#roomView', 'notebooks': '#notebookFrame', 'tasks': '#loomFrame',
    'chats': '#historyView', 'addins': '#dTools', 'settings': '#settingsTabs',
}


def as_new_browser(page, arena, **saved):
    """Start with only these saved values, and without the full controls the other tests start with."""
    # Before the page's own scripts, because the page saves its state when it is left.
    page.add_init_script("""if (!sessionStorage.getItem('tqa.test.seeded')) {
      sessionStorage.setItem('tqa.test.seeded', '1');
      localStorage.clear();
      for (const [key, value] of Object.entries(%s)) localStorage.setItem(key, value);
    }""" % json.dumps(saved))
    page.evaluate("sessionStorage.setItem('tqa.test.fresh', '1')")
    page.goto(arena.url)
    page.locator('.pane').first.wait_for()


def expect_place(page, place):
    expect(page.locator(PLACES[place])).to_be_visible()
    expect(page.locator('#chatSidebar [aria-current="page"]')).to_have_count(1)
    expect(page.locator(f'#chatSidebar [data-place="{place}"]')).to_have_attribute('aria-current', 'page')
    others = [marker for name, marker in PLACES.items() if name != place]
    for marker in others:
        expect(page.locator(marker)).to_be_hidden()


@pytest.mark.critical
def test_every_place_opens_by_click_by_address_and_with_back(page, arena):
    order = ['room', 'notebooks', 'tasks', 'chats', 'addins', 'settings', 'chat']
    for place in order:
        go(page, place)
        expect_place(page, place)
        if place != 'chat':
            assert f'view={place}' in page.url
    for place in reversed(order[:-1]):
        page.go_back()
        expect_place(page, place)
    page.go_forward()
    expect_place(page, 'notebooks')
    for place in order:
        page.goto(f'{arena.url}/?view={place}')
        expect_place(page, place)


@pytest.mark.parametrize('link,place', [
    ('/#loom', 'tasks'), ('/#loom-agents', 'tasks'), ('/?view=loom', 'tasks'), ('/?view=unknown', 'chat')])
def test_older_and_unknown_addresses_still_work(page, arena, link, place):
    page.goto(arena.url + link)
    expect_place(page, place)


def test_library_address_opens_the_library_and_back_returns_to_the_chat(page, arena):
    page.goto(arena.url)
    page.locator('.pane').first.wait_for()
    page.goto(arena.url + '/?view=library&section=prompts')
    expect(page.get_by_role('tab', name='Prompts')).to_have_attribute('aria-selected', 'true')
    page.reload()
    expect(page.get_by_role('heading', name='Prompts')).to_be_visible()
    page.go_back()
    expect_place(page, 'chat')
    expect(page.locator('#sidebarToggle')).to_be_hidden()  # the open sidebar has its own button


@pytest.mark.critical
def test_pressing_the_open_place_again_stays_there(page):
    for place in ('tasks', 'room', 'settings', 'addins'):
        go(page, place)
        go(page, place)
        expect_place(page, place)


@pytest.mark.critical
@pytest.mark.parametrize('width', [390, 768, 1440])
def test_no_place_scrolls_sideways(page, arena, width):
    page.set_viewport_size({'width': width, 'height': 844})
    as_new_browser(page, arena, **{'tqa.extras': json.dumps(['blind', 'tasks', 'jobs', 'documents'])})
    for place in PLACES:
        go(page, place)
        expect(page.locator(PLACES[place])).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), place
        if place == 'settings':
            for tab in page.locator('#settingsTabs [role=tab]:visible').all():
                tab.click()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), tab.inner_text()


@pytest.mark.critical
def test_phone_controls_are_big_enough_and_named(page, arena):
    page.set_viewport_size({'width': 390, 'height': 844})
    as_new_browser(page, arena)
    small = """root => [...document.querySelectorAll(root + ' button, ' + root + ' a[href], ' + root + ' select')]
      .filter(e => e.checkVisibility() && e.getBoundingClientRect().width)
      .map(e => ({name: e.getAttribute('aria-label') || e.title || e.innerText.trim(), h: e.getBoundingClientRect().height, w: e.getBoundingClientRect().width}))
      .filter(e => !e.name || e.h < 43.5 || e.w < 43.5)"""
    assert page.evaluate(small, 'header') == []
    assert page.evaluate(small, '#mainComposer') == []
    show_sidebar(page)
    assert page.evaluate(small, '#chatSidebar') == []
    for label in ('New chat', 'Chat', 'Rooms', 'Library', 'Add-ins', 'Settings'):
        expect(page.locator('#chatSidebar').get_by_text(label, exact=True).first).to_be_visible()


@pytest.mark.critical
@pytest.mark.parametrize('button,menu', [
    ('#toolMenuToggle', '#toolMenu'), ('#composerModel', '#quickModels'), ('#moreMenuToggle', '#moreMenu'), ('#compareToggle', '#compareMenu')])
def test_menus_open_by_key_and_give_the_focus_back(page, arena, button, menu):
    as_new_browser(page, arena)
    expect(page.locator(button)).to_be_enabled()
    page.locator(button).focus()
    page.keyboard.press('Enter')
    expect(page.locator(menu)).to_be_visible()
    expect(page.locator(button)).to_have_attribute('aria-expanded', 'true')
    assert page.evaluate('menu => document.querySelector(menu).contains(document.activeElement)', menu)
    page.keyboard.press('ArrowDown')
    assert page.evaluate('menu => document.querySelector(menu).contains(document.activeElement)', menu)
    page.keyboard.press('Escape')
    expect(page.locator(menu)).to_be_hidden()
    expect(page.locator(button)).to_be_focused()
    expect(page.locator(button)).to_have_attribute('aria-expanded', 'false')


@pytest.mark.critical
def test_dialogs_close_with_escape_and_give_the_focus_back(page, arena):
    as_new_browser(page, arena, **{'tqa.extras': json.dumps(['blind'])})
    go(page, 'library')
    page.get_by_role('tab', name='Prompts').click()
    new = page.get_by_role('button', name='New prompt')
    new.focus()
    page.keyboard.press('Enter')
    dialog = page.get_by_role('dialog', name='New prompt')
    expect(dialog.get_by_label('Name')).to_be_focused()
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)
    expect(new).to_be_focused()
    go(page, 'chat')
    compare_action(page, '#quickBlind')
    expect(page.locator('#blindCompare')).to_be_visible()
    expect(page).to_have_url(re.compile('view=smart-compare$'))
    page.get_by_role('button', name='Back to the chat').click()
    expect(page.locator('#blindCompare')).to_be_hidden()
    assert page.evaluate("document.activeElement !== document.body")


def test_phone_sidebar_keeps_the_focus_and_returns_it(page, arena):
    page.set_viewport_size({'width': 390, 'height': 844})
    as_new_browser(page, arena)
    page.locator('#sidebarToggle').click()
    expect(page.locator('#chatSidebar')).to_be_visible()
    assert page.evaluate("document.querySelector('#chatSidebar').contains(document.activeElement)")
    page.keyboard.press('Escape')
    expect(page.locator('#chatSidebar')).to_be_hidden()
    expect(page.locator('#sidebarToggle')).to_be_focused()


@pytest.mark.critical
def test_choices_of_an_older_browser_survive(page, arena):
    page.goto(arena.url)
    as_new_browser(page, arena, **{
        'tqa.mode': 'advanced', 'tq.glass': 'violet', 'tqa.extras': json.dumps(['blind']),
        'tqa.ui.v2': json.dumps({'themeVersion': 1, 'theme': 'light', 'panes': [{'engine': 'fixture', 'model': 'fixture-vision'}] * 2})})
    expect(page.locator('html')).to_have_attribute('data-theme', 'light')
    expect(page.locator('html')).to_have_attribute('data-accent', 'violet')
    expect(page.locator('body')).not_to_have_class(re.compile(r'\beasy\b'))
    expect(page.locator('.pane')).to_have_count(2)
    assert page.evaluate("[localStorage['tqa.mode'], localStorage['tq.glass'], localStorage['tqa.extras']]") == [
        'advanced', 'violet', json.dumps(['blind'])]
    page.reload()
    page.locator('.pane').first.wait_for()
    expect(page.locator('.pane')).to_have_count(2)
    expect(page.locator('html')).to_have_attribute('data-theme', 'light')


@pytest.mark.critical
def test_removed_connection_stays_removed_and_the_others_stay_as_they_were(page, arena):
    config = arena.get('/api/config').json()
    config['engines'] += [
        {'id': 'spare', 'name': 'Spare server', 'kind': 'openai', 'base_url': arena.engine.url, 'model': 'fixture-vision'},
        {'id': 'asleep', 'name': 'Asleep server', 'kind': 'openai', 'base_url': 'http://127.0.0.1:9/v1', 'model': 'later'}]
    assert arena.put('/api/config', config).status_code == 200
    before = {e['id']: e for e in arena.get('/api/config').json()['engines']}
    page.goto(arena.url + '/?view=settings&section=connections')
    card = page.locator('#engList .connection', has_text='Spare server')
    card.get_by_role('button', name='Remove').click()
    page.get_by_role('alertdialog').get_by_role('button', name='Remove').click()
    expect(card).to_have_count(0)
    page.reload()
    expect(page.locator('#engList .connection', has_text='Asleep server')).to_be_visible()
    expect(card).to_have_count(0)
    del before['spare']
    assert {e['id']: e for e in arena.get('/api/config').json()['engines']} == before
