"""The tabs of Tasks: icons in one row with the title on a phone, icons with words on a wide screen."""
import re

import pytest
from playwright.sync_api import expect

from test_loom import agent, ok, task_room, verb

pytestmark = pytest.mark.e2e
TABS = ['Tasks', 'Chat with agents', 'Agents', 'Memory']


@pytest.fixture
def filled(arena):
    key = agent(arena, 'maple')['key']
    task = task_room(arena, title='Check launch', project='Launch')
    task_room(arena, title='Check rollback', project='Operations')
    arena.post('/api/loom/chats/maple', {})
    ok(verb(arena, key, 'send_message', body='Hello from maple'))
    return task


def tab_of(page, name):
    return page.get_by_role('tab', name=re.compile('^' + name))  # the bubble also says how many are unread


def one_row(page, header):
    """All that is visible in the row is on one line, inside the window, and large enough for a finger."""
    boxes = [box for box in (node.bounding_box() for node in page.locator(f'{header} :is(button,a):visible').all()) if box]
    assert len({round(box['y'] + box['height'] / 2) for box in boxes}) == 1
    assert all(box['width'] >= 44 and box['height'] >= 44 for box in boxes), boxes
    boxes.sort(key=lambda box: box['x'])
    assert boxes[0]['x'] >= 0 and boxes[-1]['x'] + boxes[-1]['width'] <= page.viewport_size['width']
    assert all(a['x'] + a['width'] <= b['x'] + 1 for a, b in zip(boxes, boxes[1:]))
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.critical
@pytest.mark.parametrize('scheme', ['light', 'dark'])
@pytest.mark.parametrize('width', [360, 390, 412])
def test_a_phone_has_one_row_of_icons(page, arena, filled, width, scheme):
    page.emulate_media(color_scheme=scheme)
    page.set_viewport_size({'width': width, 'height': 800})
    page.goto(arena.url + '/?view=tasks')
    frame = page.frame_locator('#loomFrame')
    expect(frame.locator('.card')).to_have_count(2)
    expect(frame.locator('#tasksHeader')).to_be_hidden()  # no second header
    expect(frame.get_by_role('button', name='New task')).to_be_hidden()
    assert frame.locator('.board').bounding_box()['y'] < 80
    title, tabs = page.locator('#placeTitle'), page.locator('.task-bar [role=tab]:visible')
    assert [tab.get_attribute('title') for tab in tabs.all()] == TABS
    for name, heading, add in zip(TABS, ['Tasks', 'Chat', 'Agents', 'Memory'], ['New task', 'New chat', 'Add an agent', None]):
        tab = tab_of(page, name)
        tab.click()
        expect(tab).to_have_attribute('aria-selected', 'true')
        expect(page.locator('.task-bar [aria-selected=true]')).to_have_count(1)
        expect(title).to_have_text(heading)
        expect(tab.locator('.word')).to_be_hidden()
        if add:
            expect(page.get_by_role('button', name=add, exact=True)).to_be_visible()
        else:
            expect(page.locator('.task-bar > button:visible')).to_have_count(0)
        if width >= 390 or name != 'Tasks':
            assert title.evaluate('node => node.scrollWidth <= node.clientWidth')  # not cut
        one_row(page, '#main > header')


@pytest.mark.critical
@pytest.mark.parametrize('path', ['/?view=tasks', '/loom'])
def test_the_menu_and_the_plus_on_a_phone(page, arena, filled, path):
    page.set_viewport_size({'width': 360, 'height': 800})
    page.goto(arena.url + path)
    inside = page if path == '/loom' else page.frame_locator('#loomFrame')
    expect(inside.locator('.card')).to_have_count(2)
    if path == '/loom':
        one_row(page, '#tasksHeader')
        expect(page.get_by_role('link', name='Back to tqArena')).to_be_visible()
    chip = inside.locator('.project-chip')
    expect(chip).to_have_count(0)
    page.get_by_role('button', name='Tasks menu').click()
    page.get_by_role('searchbox', name='Search projects').fill('oper')
    expect(page.get_by_role('menuitemradio', name='Launch')).to_be_hidden()
    page.get_by_role('menuitemradio', name='Operations (1)').click()
    expect(inside.locator('.card')).to_have_count(1)
    expect(chip).to_have_text('Operations')
    chip.click()
    expect(inside.locator('.card')).to_have_count(2)
    expect(chip).to_have_count(0)
    page.get_by_role('button', name='New task', exact=True).click()
    expect(inside.get_by_role('dialog', name='New task')).to_be_visible()
    page.keyboard.press('Escape')
    page.get_by_role('tab', name='Agents', exact=True).click()
    page.get_by_role('button', name='Add an agent', exact=True).click()
    expect(inside.get_by_role('region', name='Connect an agent')).to_be_visible()
    page.get_by_role('tab', name='Chat with agents').click()
    page.get_by_role('button', name='New chat', exact=True).click()
    inside.get_by_role('dialog', name='New chat with').get_by_role('button', name='@maple').click()
    expect(inside.locator('.messages')).to_contain_text('Hello from maple')


def test_an_open_task_has_the_row_for_its_name(page, arena, filled):
    page.set_viewport_size({'width': 360, 'height': 800})
    page.goto(arena.url + '/?task=' + filled)
    expect(page.locator('#chatTitle')).to_have_text('Check launch')
    expect(page.locator('.task-bar')).to_be_hidden()
    one_row(page, '#main > header')
    page.get_by_role('button', name='All tasks').click()
    expect(page.frame_locator('#loomFrame').locator('.card')).to_have_count(2)
    page.go_back()
    expect(page.locator('#chatTitle')).to_have_text('Check launch')
    page.goto(arena.url + '/?view=tasks&section=chats&chat=maple')
    page.get_by_role('button', name='All chats', exact=True).click()
    expect(page.get_by_role('tab', name='Chat with agents')).to_have_attribute('aria-selected', 'true')


def test_the_bubble_counts_unread_chats(page, arena, filled):
    page.set_viewport_size({'width': 390, 'height': 800})
    page.goto(arena.url + '/?view=tasks')
    page.evaluate("localStorage.removeItem('tqa.room.seen')")
    page.reload()
    bubble = page.locator('#tab-chats')
    expect(bubble).to_have_attribute('aria-label', 'Chat with agents')  # the first visit: all of it is read
    page.evaluate("""() => { const map = JSON.parse(localStorage['tqa.room.seen']);
        for (const item of arenaSwitcher.items) if (item.kind === 'dm') map[item.id] = 0;
        localStorage['tqa.room.seen'] = JSON.stringify(map); arenaShell.redraw(); }""")
    expect(bubble).to_have_attribute('aria-label', 'Chat with agents, 1 unread')
    expect(bubble.locator('.count')).to_have_text('1')
    bubble.click()
    page.frame_locator('#loomFrame').locator('.chatlist button').first.click()
    expect(bubble).to_have_attribute('aria-label', 'Chat with agents')


@pytest.mark.parametrize('path', ['/?view=tasks', '/loom'])
def test_a_wide_screen_has_the_words(page, arena, filled, path):
    page.set_viewport_size({'width': 1280, 'height': 800})
    page.goto(arena.url + path)
    inside = page if path == '/loom' else page.frame_locator('#loomFrame')
    expect(inside.get_by_role('button', name='New task', exact=True)).to_be_visible()
    expect(inside.get_by_role('button', name='Project: All projects')).to_be_visible()
    for name in TABS:
        expect(tab_of(page, name).locator('.word')).to_be_visible()
    expect(page.get_by_role('button', name='Tasks menu')).to_be_hidden()
    tab_of(page, TABS[1]).click()
    expect(page.locator('#placeTitle, .place-title').first).to_have_text(TABS[1])


def test_the_words_go_before_the_row_gets_too_long(page, arena, filled, monkeypatch):
    monkeypatch.setenv('TQ_ARENA_OPS', '1')  # with the calendar and the machines there are six tabs
    arena.restart()
    page.goto(arena.url + '/?view=tasks')
    for width in (820, 1000, 1280, 1500):
        page.set_viewport_size({'width': width, 'height': 800})
        expect(page.locator('.task-bar [role=tab]:visible')).to_have_count(6)
        assert page.locator('#main > header').evaluate('node => node.scrollWidth <= node.clientWidth'), width
    page.get_by_role('tab', name='Machines').click()
    expect(page.locator('#placeTitle')).to_have_text('Machines')
    page.set_viewport_size({'width': 360, 'height': 800})
    page.get_by_role('button', name='Tasks menu').click()
    page.get_by_role('menuitem', name='Calendar').click()
    expect(page.locator('#placeTitle')).to_have_text('Calendar')
    one_row(page, '#main > header')
