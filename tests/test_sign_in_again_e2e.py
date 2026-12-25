"""A session that ends, a server that answers with a page instead of JSON, and wide tables on a phone."""
import time

import pytest
from playwright.sync_api import expect

from test_agora import configured_room
from test_no_login import start, stop
from tq_arena.vault import CredentialVault

pytestmark = pytest.mark.e2e
USER, SECRET = 'owner', 'correct horse battery staple'


@pytest.fixture
def owner(page, arena):
    """The page of a signed-in owner."""
    made = page.request.post(arena.url + '/api/auth/setup', data={'username': USER, 'password': SECRET})
    assert made.status == 200, made.text()
    page.reload()
    page.wait_for_function('window.arenaAccount?.authenticated')
    page.locator('.pane').first.wait_for()
    page.wait_for_load_state('networkidle')  # a request of the loading page would ask for the sign-in before the test does
    return page


def session_ends(page):
    page.context.clear_cookies(name='arena_session')


def sign_in(page):
    dialog = page.get_by_role('dialog', name='Sign in to tqArena')
    expect(dialog).to_contain_text('What you typed is still here')
    dialog.get_by_label('Username').fill(USER)
    dialog.get_by_label('Password', exact=True).fill(SECRET)
    dialog.get_by_role('button', name='Sign in').click()
    expect(dialog).to_have_count(0)


def test_a_message_goes_out_after_signing_in_again(owner, arena):
    owner.locator('#prompt').fill('A long question that took ten minutes')
    session_ends(owner)
    owner.locator('#send').click()
    sign_in(owner)
    expect(owner.locator('.pane').first).to_contain_text('Fixture response to: A long question that took ten minutes')


def test_a_request_of_the_page_goes_on_after_signing_in_again(owner, arena):
    session_ends(owner)
    owner.evaluate("window.answers = []; for (const name of ['One', 'Two']) api('/api/profiles', {method: 'POST', body: JSON.stringify({name, engine: 'fixture', model: 'fixture-model', params: {}, tools: []})}).then(p => answers.push(p.name), e => answers.push('error: ' + e.message)); 0")
    sign_in(owner)  # one dialog for both
    owner.wait_for_function('answers.length === 2')
    assert sorted(owner.evaluate('answers')) == ['One', 'Two']


def test_no_login_offers_the_sign_in_on_another_computer(browser, tmp_path):
    data, unlock = tmp_path / 'data', tmp_path / 'unlock'
    data.mkdir()
    CredentialVault(data / 'config.json').setup(USER, SECRET, {'engines': []})
    unlock.write_text(f'{USER}\n{SECRET}\n'); unlock.chmod(0o600)
    proc, url = start(data, unlock, '--no-login')
    context = browser.new_context(extra_http_headers={'X-Forwarded-For': '192.0.2.77'})
    try:
        page = context.new_page()
        page.goto(url)
        page.wait_for_function('window.arenaAccount?.authenticated')
        save = "action(() => api('/api/documents/settings', {method: 'PUT', body: JSON.stringify({profile: 'general'})}).then(r => { window.saved = r.profile; })); 0"
        dialog = page.get_by_role('dialog', name='Sign in to tqArena')
        page.wait_for_timeout(1500)
        expect(dialog).to_have_count(0)  # the page opens as before
        page.evaluate(save)
        expect(dialog).to_contain_text('Sign in as the owner to change settings')
        dialog.get_by_role('button', name='Cancel').click()
        expect(page.get_by_text('Sign in as the owner to change settings or run things')).to_be_visible()  # the reason stays on the page
        page.evaluate(save)
        dialog.get_by_label('Username').fill(USER)
        dialog.get_by_label('Password', exact=True).fill(SECRET)
        dialog.get_by_role('button', name='Sign in').click()
        page.wait_for_function("window.saved === 'general'")
    finally:
        context.close()
        stop(proc)


@pytest.mark.parametrize('body', ['<html><body><h1>502 Bad Gateway</h1></body></html>', '', '"text"'])
def test_a_room_says_in_words_that_the_server_failed(page, arena, body):
    room = configured_room(arena, models=('alpha', 'beta'))
    page.goto(arena.url + '/?room=' + room)
    prompt = page.get_by_label('Room message', exact=True)
    prompt.fill('Keep this text')
    page.route('**/api/rooms/*/messages', lambda route: route.fulfill(status=502, content_type='text/html', body=body))
    page.locator('#roomSend').click()
    expect(page.locator('#roomStatus')).to_have_text('tqArena could not do that (error 502). Try again in a moment.')
    expect(prompt).to_have_value('Keep this text')


def beyond_the_screen(page):
    """How many pixels the page itself is wider than the window."""
    return page.evaluate('Math.max(document.documentElement.scrollWidth, ...[...document.querySelectorAll("main, #roomThread")].filter(n => n.clientWidth).map(n => n.scrollWidth - n.clientWidth + innerWidth)) - innerWidth')


def test_the_table_of_the_drafts_scrolls_in_its_own_box_on_a_phone(page, arena):
    room = configured_room(arena, models=('alpha', 'beta'), config={'reply_limit': 0, 'synthesis': {'enabled': True}})
    page.set_viewport_size({'width': 390, 'height': 800})
    page.goto(arena.url + '/?room=' + room)
    assert arena.post(f'/api/rooms/{room}/messages', {'content': 'Compare both options'}).status_code == 202
    page.get_by_role('button', name='Show who wrote what', exact=True).click(timeout=30000)
    table = page.locator('.synth-reveal-table')
    expect(table).to_be_visible()
    message, box = page.locator('.room-message[data-kind="synth_summary"]').bounding_box(), table.locator('..').bounding_box()
    assert box['x'] >= message['x'] and box['x'] + box['width'] <= message['x'] + message['width'] + 1
    assert beyond_the_screen(page) <= 0
    assert table.evaluate('t => getComputedStyle(t.parentNode).overflowX') == 'auto'


@pytest.fixture
def ops_on(monkeypatch):
    monkeypatch.setenv('TQ_ARENA_OPS', '1')


@pytest.mark.parametrize('address', ['/ops/calendar', '/ops/calendar?embedded=1', '/?view=tasks&section=calendar'])
def test_the_week_scrolls_in_its_own_box_on_a_phone(ops_on, owner, arena, address):
    made = owner.evaluate("""(async () => {  // the grid is there once a machine and a task are
        await post('/api/machines', {name: 'box-1'}); const room = await post('/api/rooms', {});
        await api(`/api/rooms/${room.id}/task`, {method: 'PUT', body: JSON.stringify({title: 'T', goal: 'G'})}); return 'ok'; })()""")
    assert made == 'ok'
    owner.set_viewport_size({'width': 390, 'height': 800})
    owner.goto(arena.url + address)
    page = owner.frame_locator('iframe[src*="calendar"]') if 'view' in address else owner
    page.get_by_role('button', name='Week', exact=True).click()
    grid = page.locator('#calendarScroll')
    expect(page.locator('#days[data-view=week]')).to_be_visible()
    time.sleep(.3)
    size = grid.evaluate('g => ({page: Math.max(document.documentElement.scrollWidth, document.querySelector("main").scrollWidth) - innerWidth, right: g.getBoundingClientRect().right - innerWidth, own: g.scrollWidth > g.clientWidth})')
    assert size['page'] <= 0 and size['right'] <= 0 and size['own'], size
