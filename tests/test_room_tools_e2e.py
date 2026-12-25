"""The + menu of a Room has the tools of a chat, for all models in the Room."""
import httpx
import pytest
from playwright.sync_api import expect

from test_room_tool_choice import names, room, with_engines

pytestmark = pytest.mark.e2e


@pytest.fixture(params=[(360, 780), (1280, 900)], ids=['phone', 'desktop'])
def window(browser, request):
    width, height = request.param
    phone = width < 800
    context = browser.new_context(viewport={'width': width, 'height': height}, has_touch=phone, device_scale_factor=2 if phone else 1)
    errors = []

    def new(address):
        page = context.new_page()
        page.set_default_timeout(15000)
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto(address)
        return page
    yield new
    context.close()
    assert errors == []


def plus(page):
    page.locator('#roomPlus').click()
    return page.locator('#roomPlusMenu')


def tool(page, name):
    return page.locator('#roomPlusMenu').get_by_role('menuitemcheckbox', name=name, exact=True)


def ask(page, text):
    box = page.get_by_label('Room message', exact=True)
    box.click()
    box.fill(text)
    page.get_by_role('button', name='Send to room', exact=True).click()


def fits(page):
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


def test_search_and_other_tools_in_a_room(window, arena, engine):
    rid = room(arena, 'ada', 'ben')
    page = window(arena.url + '/?room=' + rid)
    chips = page.locator('#roomToolChips')
    expect(chips).to_have_text('Web search')  # a new Room can search, and shows it
    plus(page)
    expect(tool(page, 'Web search')).to_have_attribute('aria-checked', 'true')
    expect(tool(page, 'Read web pages')).to_have_attribute('aria-checked', 'false')
    expect(page.locator('#roomToolItems .tool-setup')).to_be_visible()  # no picture server here
    for item in page.locator('#roomToolItems .tool-option').all():
        at = item.bounding_box()
        assert at['height'] >= 44 or page.viewport_size['width'] > 800
        assert at['x'] >= 0 and at['x'] + at['width'] <= page.viewport_size['width']
    fits(page)
    tool(page, 'Read web pages').click()
    expect(tool(page, 'Read web pages')).to_have_attribute('aria-checked', 'true')  # the menu stays open for the next one
    page.keyboard.press('Escape')
    expect(chips.locator('.chip')).to_have_count(2)
    page.reload()
    expect(chips.locator('.chip')).to_have_count(2)

    ask(page, '@ben TOOL what is new?')
    answer = page.locator('.room-message[data-author=ben]')
    expect(answer.locator('.searches')).to_contain_text('Searched')
    answer.locator('.searches summary').first.click()
    link = answer.locator('.searches a').first
    expect(link).to_be_visible()
    expect(link).to_have_attribute('href', 'https://example.com/0')
    assert names(engine.requests[-1]['body']) == {'web_search', 'web_extract'}
    fits(page)

    page.get_by_role('button', name='Switch off Web search').click()
    expect(chips).to_have_text('Read web pages')
    expect(page.locator('#roomStatus')).to_have_text('Ready')
    before = len(engine.requests)
    ask(page, '@ada hello')
    expect(page.locator('.room-message[data-author=ada]')).to_contain_text('Fixture response')
    assert names(engine.requests[before]['body']) == {'web_extract'}


def test_two_windows_on_one_room(window, arena):
    rid = room(arena, 'ada')
    one, two = window(arena.url + '/?room=' + rid), window(arena.url + '/?room=' + rid)
    expect(two.locator('#roomToolChips')).to_have_text('Web search')
    plus(two)
    expect(tool(two, 'Read web pages')).to_have_attribute('aria-checked', 'false')
    one.bring_to_front()
    plus(one)
    tool(one, 'Web search').click()
    tool(one, 'Read web pages').click()
    expect(tool(two, 'Read web pages')).to_have_attribute('aria-checked', 'true')
    expect(tool(two, 'Web search')).to_have_attribute('aria-checked', 'false')
    expect(two.locator('#roomToolChips')).to_have_text('Read web pages')
    assert arena.get(f'/api/rooms/{rid}').json()['tools'] == ['web_extract']


def test_the_menu_says_what_cannot_be_used(window, arena):
    with_engines(arena, plain='/text-only/v1')
    rid = room(arena, 'ada', ('ben', 'plain'))
    arena.post('/api/loom/agents', {'name': 'helper', 'runtime': 'rest', 'rooms': '*'})
    arena.put(f'/api/rooms/{rid}/agents/helper', {})
    config = arena.get('/api/config').json()
    assert arena.put('/api/config', {**config, 'tools_off': ['web_search']}).status_code == 200
    page = window(arena.url + '/?room=' + rid)
    menu = plus(page)
    expect(tool(page, 'Web search')).to_be_disabled()
    expect(tool(page, 'Web search')).to_contain_text('Switched off in Add-ins')
    expect(tool(page, 'Web search')).to_have_attribute('aria-checked', 'false')
    expect(menu).to_contain_text('@ben answers without tools: the model or its server cannot use them.')
    expect(menu).to_contain_text('@helper uses its own tools.')
    expect(tool(page, 'Read web pages')).to_be_enabled()
    page.keyboard.press('Escape')
    expect(page.locator('#roomToolChips')).to_be_empty()
    fits(page)


def test_the_menu_opened_while_the_room_is_loading(window, arena):
    with_engines(arena, plain='/text-only/v1')
    rid = room(arena, ('ben', 'plain'))
    page = window(arena.url + '/?view=chat')
    page.wait_for_load_state('networkidle')  # Firefox reports requests that are cut off by leaving the page
    page.route(f'**/api/rooms/{rid}', lambda route: (page.wait_for_timeout(800), route.continue_()))
    page.goto(arena.url + '/?room=' + rid, wait_until='commit')
    page.locator('#roomPlus').click()
    expect(page.locator('#roomPlusMenu')).to_contain_text('@ben answers without tools')


def test_a_room_of_agents_only_has_no_switches(window, arena):
    arena.post('/api/loom/agents', {'name': 'helper', 'runtime': 'rest', 'rooms': '*'})
    rid = arena.post('/api/rooms', {}).json()['id']
    arena.put(f'/api/rooms/{rid}/agents/helper', {})
    page = window(arena.url + '/?room=' + rid)
    menu = plus(page)
    expect(menu).to_contain_text('No model is in this Room.')
    expect(menu).to_contain_text('@helper uses its own tools.')
    expect(menu.locator('.tool-option')).to_have_count(0)
    expect(page.locator('#roomToolChips')).to_be_empty()


def test_a_change_that_is_refused_goes_back(window, arena):
    rid = room(arena, 'ada')
    page = window(arena.url + '/?room=' + rid)
    expect(page.locator('#roomToolChips')).to_have_text('Web search')
    page.route('**/tools', lambda route: route.fulfill(status=500, json={'detail': 'Not now'}) if route.request.method == 'PATCH' else route.continue_())
    plus(page)
    tool(page, 'Read web pages').click()
    expect(tool(page, 'Read web pages')).to_have_attribute('aria-checked', 'false')
    expect(page.locator('body')).to_contain_text('The change for this Room could not be saved: Not now')
    assert arena.get(f'/api/rooms/{rid}').json()['tools'] == ['web_search']


def test_news_of_the_room_do_not_undo_a_change_on_its_way(window, arena):
    rid = room(arena, 'ada')
    page = window(arena.url + '/?room=' + rid)
    held = []
    page.route('**/tools', lambda route: held.append(route) if route.request.method == 'PATCH' else route.continue_())
    plus(page)
    tool(page, 'Read web pages').click()
    httpx.patch(f'{arena.url}/api/rooms/{rid}', json={'summary': 'Another name'}, timeout=10)  # the page gets the whole Room, still without the change
    expect(page.locator('body')).to_contain_text('Another name')
    expect(tool(page, 'Read web pages')).to_have_attribute('aria-checked', 'true')
    with page.expect_response(lambda r: r.request.method == 'PATCH'):
        held[0].continue_()
    expect(page.locator('#roomToolChips .chip')).to_have_count(2)
    assert arena.get(f'/api/rooms/{rid}').json()['tools'] == ['web_search', 'web_extract']


def test_a_slow_look_at_the_room_does_not_undo_a_change(window, arena):
    """The menu asks the server who can use tools. That takes as long as the slowest model server, and the user is faster."""
    rid = room(arena, 'ada')
    page = window(arena.url + '/?room=' + rid)
    slow = []

    def look(route):
        if route.request.method == 'GET' and not slow:
            slow.append(route)
        else:
            route.continue_()
    before = arena.get(f'/api/rooms/{rid}/tools').json()
    page.route('**/tools', look)
    plus(page)
    with page.expect_response(lambda r: r.request.method == 'PATCH'):
        tool(page, 'Read web pages').click()
    page.wait_for_timeout(300)
    slow[0].fulfill(json=before)
    page.wait_for_timeout(400)
    expect(tool(page, 'Read web pages')).to_have_attribute('aria-checked', 'true')
    expect(page.locator('#roomToolChips .chip')).to_have_count(2)
