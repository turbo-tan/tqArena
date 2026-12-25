"""From a Room, a task and a direct message to every other one: with the title, the sidebar, a link and the Back button."""
import re

import httpx
import pytest
from playwright.sync_api import expect

from test_loom import agent, ok, verb

pytestmark = pytest.mark.e2e
PHONE, DESKTOP = {'width': 390, 'height': 844}, {'width': 1280, 'height': 900}


@pytest.fixture
def place(arena):
    key = agent(arena, 'maple')['key']
    rooms = {}
    for name in ('Team', 'New shop sign'):
        rooms[name] = arena.post('/api/rooms', {'settings': {}}).json()['id']
        arena.put(f'/api/rooms/{rooms[name]}/agents/maple', {})
        assert arena.post(f'/api/rooms/{rooms[name]}/comment', {'content': 'Welcome to ' + name}).status_code == 201
        ok(httpx.patch(arena.url + f'/api/rooms/{rooms[name]}', json={'summary': name}, timeout=10))
    for name in ('Closed days', 'Sort the photos'):
        rooms[name] = ok(verb(arena, key, 'create_task', title=name, goal='G', idempotency_key=name))['id']
        ok(verb(arena, key, 'add_task_comment', task_id=rooms[name], body='Work on ' + name, idempotency_key='c' + name))
    rooms['@maple'] = arena.post('/api/loom/chats/maple', {}).json()['room']
    ok(verb(arena, key, 'send_message', body='Hello from maple'))
    ok(arena.put(f'/api/rooms/{rooms["Team"]}/pin', {'pinned': True}))
    return key, rooms


def text_of(page, name):
    """What the page shows once this conversation is open."""
    if name in ('Team', 'New shop sign'):
        return page.locator('#roomThread'), 'Welcome to ' + name
    return page.frame_locator('#loomFrame').locator('.messages'), 'Hello from maple' if name == '@maple' else 'Work on ' + name


def is_open(page, name):
    where, text = text_of(page, name)
    expect(where).to_contain_text(text)
    expect(page.locator('#chatTitle')).to_have_text(name)


def choose(page, name):
    page.locator('#chatTitle').click()
    page.locator('#switcher .side-open', has_text=name).first.click()
    expect(page.locator('#switcher')).to_have_count(0)
    is_open(page, name)


@pytest.mark.parametrize('size', [PHONE, DESKTOP], ids=['phone', 'desktop'])
def test_the_title_leads_everywhere_and_back(page, arena, place, size):
    _, rooms = place
    page.set_viewport_size(size)
    page.goto(arena.url + '/?room=' + rooms['New shop sign'])
    is_open(page, 'New shop sign')
    way = ['Closed days', 'Sort the photos', '@maple', 'Team', 'New shop sign', '@maple']
    for name in way:
        choose(page, name)
    expect(page).to_have_url(re.compile('chat=maple'))
    for name in ['New shop sign', 'Team', '@maple', 'Sort the photos', 'Closed days', 'New shop sign']:
        page.go_back()
        is_open(page, name)
    page.go_forward()
    is_open(page, 'Closed days')
    page.reload()
    is_open(page, 'Closed days')


def test_the_sheet_has_groups_a_search_and_marks(page, arena, place):
    key, rooms = place
    page.set_viewport_size(PHONE)
    page.evaluate("localStorage.removeItem('tqa.room.seen')")  # a first visit: what is there now counts as read
    page.goto(arena.url + '/?task=' + rooms['Closed days'])
    is_open(page, 'Closed days')
    ok(verb(arena, key, 'add_task_comment', task_id=rooms['Sort the photos'], body='Two more', idempotency_key='late'))
    page.locator('#chatTitle').click()
    sheet = page.get_by_role('dialog', name='Go to')
    expect(sheet.locator('h3')).to_have_text(['Pinned', 'Rooms', 'Tasks', 'Chat with agents'])
    expect(sheet.locator('[aria-current=true]')).to_have_count(1)
    expect(sheet.locator('[aria-current=true]')).to_contain_text('Closed days')
    fresh = sheet.locator('.side-row', has=page.get_by_role('img', name='Unread'))
    expect(fresh).to_have_count(1)
    expect(fresh).to_contain_text('Sort the photos')
    assert sheet.get_by_role('region', name='Tasks').locator('.side-row').first.get_attribute('data-id') == rooms['Sort the photos']
    box = fresh.bounding_box()
    assert box['height'] >= 44 and box['x'] >= 0 and box['x'] + box['width'] <= 390
    sheet.get_by_role('searchbox').fill('photos')
    expect(sheet.locator('.side-row')).to_have_count(1)
    page.keyboard.press('Enter')
    is_open(page, 'Sort the photos')
    page.locator('#chatTitle').click()
    expect(page.locator('#switcher .side-open').first).to_be_visible()
    expect(fresh).to_have_count(0)  # it has been read
    page.keyboard.press('ArrowDown')
    expect(page.locator('#switcher .side-open').first).to_be_focused()
    page.keyboard.press('Escape')
    expect(page.locator('#chatTitle')).to_be_focused()


def test_the_sidebar_shows_the_same_list_in_rooms_and_tasks(page, arena, place):
    _, rooms = place
    page.goto(arena.url + '/?task=' + rooms['Closed days'])
    is_open(page, 'Closed days')
    side = page.locator('#sidebarChats')
    expect(side.locator('h3')).to_have_text(['Pinned', 'Rooms', 'Tasks', 'Chat with agents'])
    expect(side.locator('[aria-current=true]')).to_contain_text('Closed days')
    side.locator('.side-open', has_text='Team').click()
    is_open(page, 'Team')
    expect(side.locator('[aria-current=true]')).to_contain_text('Team')
    side.locator('.side-open', has_text='@maple').click()
    is_open(page, '@maple')


def test_tasks_alone_on_their_page_have_the_list_too(page, arena, place):
    _, rooms = place
    page.goto(arena.url + '/loom?task=' + rooms['Closed days'])
    page.get_by_role('button', name='Closed days').click()
    page.locator('#switcher .side-open', has_text='@maple').click()
    expect(page.locator('.messages')).to_contain_text('Hello from maple')
    page.locator('.switches', has_text='@maple').click()
    page.locator('#switcher .side-open', has_text='New shop sign').click()
    is_open(page, 'New shop sign')


def test_an_old_link_opens_its_own_room(page, arena, place):
    _, rooms = place
    for _ in range(101):
        arena.post('/api/rooms', {'settings': {}})
    page.goto(arena.url + '/?room=' + rooms['New shop sign'])
    is_open(page, 'New shop sign')
    page.locator('#chatTitle').click()
    group = page.locator('#switcher').get_by_role('region', name='Rooms')
    group.get_by_role('button', name=re.compile('Show all')).click()
    assert group.locator('.side-row').count() == 102
