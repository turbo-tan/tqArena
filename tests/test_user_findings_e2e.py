"""What people found when they used the new pages without help. Each test fails on the version they used (bcd6dbe)."""
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playwright.sync_api import expect

from conftest import compare_action, go, open_listed
from test_regressions_e2e import finished, generate

pytestmark = pytest.mark.e2e


def at_end(page, selector='.pane .body'):
    page.wait_for_function('s => { const el = document.querySelector(s); return el && el.scrollHeight > el.clientHeight + 200 && el.scrollHeight - el.scrollTop - el.clientHeight < 60; }', arg=selector)


# Chat: the end stays in view

@pytest.mark.critical
def test_every_long_answer_is_followed_until_the_reader_scrolls_up(page):
    body = page.locator('.pane .body').first
    # The finished text is shorter than the running one (line breaks become one paragraph): nobody scrolled.
    for number in ('first', 'second', 'third'):
        generate(page, f'LONG {number} question'); finished(page)
        at_end(page)
        expect(page.locator('.jump-latest').first).to_be_hidden()
    body.hover()
    page.mouse.wheel(0, -600)
    expect(page.locator('.jump-latest').first).to_be_visible()
    # Reading further up is not disturbed by an answer that ends, but a new question shows its answer.
    generate(page, 'LONG fourth question')
    at_end(page)
    finished(page)
    at_end(page)


@pytest.mark.critical
def test_reading_further_up_is_not_moved_when_the_answer_ends(page):
    body = page.locator('.pane .body').first
    generate(page, 'LONG first question'); finished(page)
    generate(page, 'SLOW ' + 'and not that short ' * 12)
    expect(page.locator('.pane .dot.run')).to_have_count(1)
    body.hover()
    page.mouse.wheel(0, -500)
    expect(page.locator('.jump-latest').first).to_be_visible()
    page.wait_for_timeout(400)  # the browser finishes the wheel movement
    top = body.evaluate('el => el.scrollTop')
    assert top > 0 and page.locator('.pane .dot.run').count()
    finished(page)
    page.wait_for_timeout(300)
    assert abs(body.evaluate('el => el.scrollTop') - top) < 5
    expect(page.locator('.jump-latest').first).to_be_visible()


def test_try_again_shows_the_new_answer(page):
    generate(page, 'LONG question'); finished(page)
    page.locator('.pane .body').first.hover()
    page.mouse.wheel(0, -900)
    expect(page.locator('.jump-latest').first).to_be_visible()
    page.get_by_role('button', name='Try again').last.evaluate('b => b.click()')
    at_end(page); finished(page); at_end(page)


def test_saved_chat_opens_at_its_end_and_an_empty_chat_has_no_jump_button(page):
    generate(page, 'LONG kept'); finished(page)
    chat = page.evaluate('sessionId')
    page.locator('.pane .body').first.hover()
    page.mouse.wheel(0, -900)
    expect(page.locator('.jump-latest').first).to_be_visible()
    page.locator('#sidebarNew').click()
    expect(page.locator('.jump-latest').first).to_be_hidden()
    open_listed(page, chat)
    at_end(page)
    expect(page.locator('.jump-latest').first).to_be_hidden()
    page.reload()
    at_end(page)
    go(page, 'settings'); go(page, 'chat')
    at_end(page)


# Preview

@pytest.mark.critical
def test_a_preview_belongs_to_its_chat_and_comes_back_with_it(page):
    page.set_viewport_size({'width': 1440, 'height': 900})
    generate(page, 'HTML page'); finished(page)
    panel = page.locator('#modal')
    page.evaluate("src => openArtifact(src, 'HTML preview', panes[0])", '<button id="grow" onclick="this.textContent=`Grown`">Grow</button>')
    page.frame_locator('#mFrame').locator('#grow').click()
    for place in ('room', 'library', 'settings'):
        go(page, place)
        expect(panel).to_be_hidden()
    go(page, 'chat')
    expect(panel).to_be_visible()
    expect(page.frame_locator('#mFrame').locator('#grow')).to_have_text('Grown')  # not started again
    page.locator('#sidebarNew').click()
    expect(panel).to_be_hidden()
    go(page, 'room'); go(page, 'chat')
    expect(panel).to_be_hidden()


@pytest.mark.parametrize('width', [1024, 1440])
def test_the_buttons_of_a_preview_keep_one_line_and_their_names(page, width):
    page.set_viewport_size({'width': width, 'height': 800})
    generate(page, 'HTML page'); finished(page)
    page.evaluate("openArtifact('<p>x</p>', 'HTML preview', panes[0])")
    buttons = page.locator('.pv-actions button:visible')
    assert len({round(box['y']) for box in (b.bounding_box() for b in buttons.all())}) == 1
    for name in ('Change', 'Code', 'Full screen'):
        expect(page.locator('#modal').get_by_role('button', name=name, exact=True)).to_be_visible()


class Listener:
    """Another site. It writes down who asks it for something."""
    def __init__(self):
        self.asked = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.asked.append(self.path)
                self.send_response(200); self.send_header('Content-Type', 'image/svg+xml'); self.end_headers()
                self.wfile.write(b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"/>')

            def log_message(self, *_):
                pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def elsewhere():
    listener = Listener()
    yield listener
    listener.server.shutdown()


@pytest.mark.critical
@pytest.mark.parametrize('way', [
    '<script>location.href = "URL"</script>',
    '<script>location.replace("URL")</script>',
    '<meta http-equiv="refresh" content="0;url=URL">',
    '<a id="out" href="URL">x</a><script>document.getElementById("out").click()</script>',
    '<form id="out" action="URL"><input name="a"></form><script>document.getElementById("out").submit()</script>',
], ids=['href', 'replace', 'refresh', 'link', 'form'])
def test_code_in_a_preview_cannot_open_another_site(page, elsewhere, way):
    page.evaluate('src => openArtifact(src, "HTML preview", null)', '<p id="here">here</p>' + way.replace('URL', elsewhere.url + '/leak?text=private'))
    page.wait_for_timeout(1500)
    assert elsewhere.asked == []


def test_a_preview_has_no_calls_between_browsers(page):
    page.evaluate('src => openArtifact(src, "HTML preview", null)', '<p id="kind"></p><script>document.getElementById("kind").textContent = typeof RTCPeerConnection + " " + typeof webkitRTCPeerConnection</script>')
    expect(page.frame_locator('#mFrame').locator('#kind')).to_have_text('undefined undefined')


# Text from models: nothing leaves this computer by reading it

@pytest.mark.critical
def test_an_answer_loads_no_picture_from_another_site_unasked(page, elsewhere):
    source = f'''![chart]({elsewhere.url}/a.png?q=private)

<img srcset="{elsewhere.url}/b.png 1x" alt="b"> <video poster="{elsewhere.url}/c.png" src="{elsewhere.url}/d.mp4"></video>
<svg><image href="{elsewhere.url}/e.png"/><rect fill="url({elsewhere.url}/f.svg#x)" width="9" height="9"/></svg>
<table background="{elsewhere.url}/g.png"><tr><td>cell</td></tr></table><p style="background:url({elsewhere.url}/h.png)">text</p>

- [x] done
'''
    page.evaluate('src => { const box = document.createElement("div"); box.id = "probe"; document.querySelector(".pane .body").append(box); renderMd(box, src); }', source)
    probe = page.locator('#probe')
    expect(probe).to_contain_text('cell')
    page.wait_for_timeout(800)
    assert elsewhere.asked == []
    expect(probe.locator('input[type=checkbox]')).to_have_count(1)  # a task list keeps its boxes
    show = probe.get_by_role('button', name=re.compile('Show the picture "chart" from 127.0.0.1'))
    show.click()
    expect(probe.locator('img[alt=chart]')).to_be_visible()
    assert elsewhere.asked == ['/a.png?q=private']


def test_an_answer_cannot_draw_a_form_that_looks_like_the_page(page):
    page.evaluate('''() => { const box = document.createElement("div"); box.id = "probe"; document.querySelector(".pane .body").append(box);
      renderMd(box, '<form action="/x"><input name="password"><textarea></textarea><select><option>a</option></select><button>Sign in</button></form><style>body{display:none}</style>end'); }''')
    expect(page.locator('#probe')).to_contain_text('end')
    expect(page.locator('#probe').locator('form,input,textarea,select,button,style')).to_have_count(0)


# Connections

@pytest.mark.critical
def test_try_again_sends_the_question_that_got_no_answer(page, engine):
    generate(page, 'First question'); finished(page)
    page.evaluate('''() => { const p = panes[0], last = p.history.at(-1); last.status = "failed"; last.error = "ConnectError"; last.content = "";
      replayHistory(p, p.element); setEngineDown(p, p.element, "No connection"); }''')
    before = len(engine.requests)
    page.locator('.eng-down .retry').click()
    expect(page.locator('.msg.asst').last).to_contain_text('Fixture response to: First question'); finished(page)
    assert len(engine.requests) == before + 1
    expect(page.locator('.eng-down')).to_be_hidden()


def connect(page, address, name=None):
    card = page.locator('.onboarding:visible')
    card.get_by_role('button', name='Enter an address').click()
    if name:
        card.get_by_text('More options', exact=True).click()
        card.locator('.ob-name').fill(name)
    card.locator('.ob-url').fill(address)
    card.locator('.ob-connect').click()
    return card


@pytest.mark.critical
def test_connecting_in_the_settings_stays_there_and_gives_each_connection_its_own_name(page, arena, engine):
    generate(page, 'Keep this chat'); finished(page)
    chat = page.evaluate('sessionId')
    go(page, 'settings', 'connections')
    for _ in range(3):
        page.locator('#engAdd').click()
        card = connect(page, engine.url)
        expect(card.locator('.ob-model')).to_be_visible()
        card.locator('.ob-connect').click()
        expect(card).to_have_count(0)
        assert page.evaluate('document.body.dataset.place') == 'settings'
    names = [e['name'] for e in arena.get('/api/config').json()['engines']]
    assert len(names) == 4 and len(set(names)) == 4, names
    go(page, 'chat')
    assert page.evaluate('sessionId') == chat
    expect(page.locator('.msg.asst')).to_contain_text('Keep this chat')


@pytest.mark.critical
def test_another_model_can_be_connected_from_the_comparison(page, arena, engine):
    generate(page, 'Keep this chat'); finished(page)
    page.locator('#compareToggle').click()
    page.get_by_role('menuitem', name='Compare with another model').click()
    picker = page.locator('#modelPicker')
    picker.get_by_role('button', name='Connect another model').click()
    card = connect(page, engine.url, 'Second server')
    expect(card.locator('.ob-model')).to_be_visible()
    card.locator('.ob-model').select_option('fixture-vision')
    card.locator('.ob-connect').click()
    apply = picker.get_by_role('button', name='Add to comparison')
    expect(apply).to_be_focused()
    apply.click()
    expect(page.locator('.pane')).to_have_count(2)
    assert page.evaluate('panes.map(p => p.model)')[1] == 'fixture-vision'
    expect(page.locator('.pane').first.locator('.msg.asst')).to_contain_text('Keep this chat')


@pytest.mark.parametrize('address', ['not an address', 'http://', 'a b:80'])
def test_a_wrong_address_is_named_with_an_example(page, address):
    go(page, 'settings', 'connections')
    page.locator('#engAdd').click()
    card = connect(page, address)
    expect(card).to_contain_text('This is not an address. Example: 127.0.0.1:8086')


# Comparison and chat list

def test_the_line_about_a_comparison_goes_away_with_it(page):
    compare_action(page, '#quickCompare')
    page.locator('#modelPickerApply').click()
    expect(page.locator('.pane')).to_have_count(2)
    page.locator('#prompt').fill('Compare this'); page.locator('#send').click()
    expect(page.locator('#groupStat')).not_to_be_empty(); finished(page)
    compare_action(page, '#compareStop')
    if page.locator('dialog[open]').count():
        page.locator('dialog[open] .pri').last.click()
    expect(page.locator('.pane')).to_have_count(1)
    expect(page.locator('#groupStat')).to_be_empty()


def test_a_question_to_two_models_counts_once(page, arena):
    compare_action(page, '#quickCompare')
    page.locator('#modelPickerApply').click()
    expect(page.locator('.pane')).to_have_count(2)
    page.locator('#prompt').fill('Compare this'); page.locator('#send').click(); finished(page)
    page.wait_for_function("async () => (await (await fetch('/api/sessions')).json())[0]?.turns > 0")
    page.wait_for_timeout(1000)
    assert arena.get('/api/sessions').json()[0]['turns'] == 1


# Keyboard and accounts

def test_the_first_tab_skips_the_sidebar(page):
    page.evaluate('document.activeElement.blur()')
    page.locator('#skipLink').focus()
    expect(page.locator('#skipLink')).to_be_in_viewport()
    page.keyboard.press('Enter')
    expect(page.locator('#prompt')).to_be_focused()
    expect(page.get_by_role('main')).to_have_count(1)


@pytest.mark.critical
def test_another_account_is_told_about_owner_pages_and_not_about_the_server(page, arena):
    password = 'fixture-password-long-enough'
    assert page.request.post(arena.url + '/api/auth/setup', data={'username': 'owner', 'password': password}).status == 200
    page.reload(); page.wait_for_function('window.arenaAccount?.authenticated === true')
    go(page, 'settings', 'privacy')
    page.get_by_role('button', name='New account').click()
    form = page.get_by_role('dialog', name='New account')
    form.get_by_label('Name', exact=True).fill('member1')
    form.get_by_label('First password').fill(password)
    form.locator('#accountEngines input').first.evaluate('box => { box.checked = true; box.dispatchEvent(new Event("change", {bubbles: true})); }')
    form.get_by_role('button', name='Create account').click()
    expect(page.locator('#accountsPanel')).to_contain_text('member1')
    page.locator('#accountSignOut').click()
    sign_in = page.get_by_role('dialog', name='Sign in to tqArena', exact=True)
    sign_in.wait_for()
    # Escape cannot close it: nothing behind it works.
    for _ in range(3):
        page.keyboard.press('Escape')
    expect(sign_in).to_be_visible()
    sign_in.get_by_label('Username', exact=True).fill('member1')
    field = sign_in.get_by_label('Password', exact=True)
    field.fill(password)
    sign_in.get_by_label('Show what I type').check()
    assert field.get_attribute('type') == 'text'
    asked = []
    page.on('request', lambda r: asked.append(r.url))
    sign_in.get_by_role('button', name='Sign in', exact=True).click()
    page.wait_for_function("window.arenaAccount?.username === 'member1'")
    page.locator('#grid .pane').first.wait_for(state='attached')
    go(page, 'chat')
    expect(page.locator('.chat-welcome')).to_be_visible()
    page.wait_for_timeout(500)
    assert not [url for url in asked if '/api/engines/status' in url]
    expect(page.locator('.chat-welcome')).not_to_contain_text('Checking')
    for starter in ('Make a picture', 'Ask about a document'):
        expect(page.locator('.chat-welcome')).not_to_contain_text(starter)
    go(page, 'settings', 'privacy')
    expect(page.locator('#vaultControl')).to_be_hidden()  # "Sign out" does it
    expect(page.locator('#accountSignOut')).to_be_visible()
    for address in ('/loom', '/notebook', '/ops/calendar', '/ops/slots'):
        answer = page.goto(arena.url + address)
        assert answer.status == 403
        expect(page.get_by_role('heading')).to_have_text('This page is for the owner')
    page.get_by_role('link', name='Back to tqArena').click()
    expect(page.locator('#prompt')).to_be_visible()


# Rooms and pictures

def room(page, arena, tools, name='reviewer'):
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Mina', 'tools': tools, 'params': {}}).json()
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    assert arena.post(f'/api/rooms/{rid}/participants', {'slug': name, 'profile_id': profile['id'], 'budget': {'cooldown': 0}}).status_code == 200
    page.goto(arena.url + '/?room=' + rid)
    expect(page.locator('#roomPrompt')).to_be_visible()
    return rid, profile['id']


@pytest.mark.critical
def test_one_press_lets_somebody_in_a_room_make_the_picture(page, arena, engine):
    engine.image_models = True
    config = arena.get('/api/config').json()
    assert arena.put('/api/config', {**config, 'image_server': engine.url}).status_code == 200
    rid, profile = room(page, arena, [])
    page.locator('#roomPrompt').fill('Draw a picture of a TOOL')
    page.get_by_role('button', name='Send to room', exact=True).click()
    page.get_by_role('button', name=re.compile('^Let .* make pictures$')).click()
    picture = page.locator('#roomThread figure.gen-image')
    expect(picture).to_have_count(1)
    saved = next(p for p in arena.get('/api/profiles').json()['profiles'] if p['id'] == profile)
    assert 'generate_image' in saved['tools']
    expect(page.locator('#roomStatus')).to_have_text('Ready')
    picture.get_by_role('button', name='Make another').click()
    expect(page.locator('.room-message').nth(2)).to_contain_text('Make another picture: a red cube')
    expect(page.locator('.room-message')).to_have_count(4)


def test_a_room_calls_people_by_name_and_a_message_can_be_copied(page, arena):
    room(page, arena, [])
    page.locator('#roomPrompt').fill('Hello there')
    page.get_by_role('button', name='Send to room', exact=True).click()
    messages = page.locator('.room-message')
    expect(messages).to_have_count(2)
    expect(messages.first.locator('.room-message-header')).to_contain_text('You')
    expect(messages.first.locator('.room-message-header')).not_to_contain_text('human')
    expect(messages.last.get_by_role('button', name='Copy')).to_be_visible()


def test_a_tool_is_named_in_words(page):
    assert page.evaluate("profiles.callName('machine_info__disk_usage')") == 'Machine info: disk usage'


def test_a_task_dialog_starts_in_its_first_field(page, arena):
    page.goto(arena.url + '/loom')
    page.get_by_role('button', name='New task').first.click()
    expect(page.locator('#ntName')).to_be_focused()


def test_a_phone_shows_every_button_of_a_preview(page):
    page.set_viewport_size({'width': 390, 'height': 844})
    generate(page, 'HTML page'); finished(page)
    page.evaluate("openArtifact('<p>x</p>', 'HTML preview', panes[0]); openArtifact('<p>y</p>', 'HTML preview', panes[0])")
    for button in page.locator('#modal .bar button:visible').all():
        box = button.bounding_box()
        assert box['x'] >= 0 and box['x'] + box['width'] <= 390, button.inner_text()


@pytest.mark.critical
def test_the_first_connection_form_survives_a_redraw(page, arena):
    config = arena.get('/api/config').json()
    arena.put('/api/config', {**config, 'engines': []})
    page.reload()
    page.locator('.onboarding').get_by_role('button', name='Enter an address').click()
    page.locator('.onboarding .ob-url').fill('127.0.0.1:80')
    page.evaluate('replayHistory(panes[0], panes[0].element)')  # as after the account, the status or the chats arrive
    expect(page.locator('.onboarding .ob-url')).to_have_value('127.0.0.1:80')
    expect(page.locator('.onboarding .ob-url')).to_be_focused()


def test_the_wheel_stops_the_following_before_the_page_has_moved(page):
    generate(page, 'LONG first question'); finished(page)
    generate(page, 'SLOW ' + 'and not that short ' * 12)
    expect(page.locator('.pane .dot.run')).to_have_count(1)
    page.locator('.pane .body').first.evaluate("body => { body.dispatchEvent(new WheelEvent('wheel', {deltaY: -100})); body.append('x'); }")
    assert page.locator('.pane .body').first.evaluate('body => body.tqaFollowOutput') is False
