"""Room UI gates over real HTTP and WebSocket transports."""
from pathlib import Path
import pytest
from playwright.sync_api import expect
from conftest import go, menu_action, open_listed
from test_agora import configured_room
from test_room_tools import room_with_profile

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


def test_room_setup_collapses_and_leaves_space_for_discussion(page, arena):
    import os
    rid = configured_room(arena, models=('alpha',), config={'reply_limit': 0})
    page.set_viewport_size({'width': 1920, 'height': 1080})
    page.goto(arena.url + '/?room=' + rid)
    room = page.locator('#roomView')
    expect(room).to_be_visible()
    expect(page.locator('#nseg')).to_be_hidden()
    expect(page.locator('#compareToggle')).to_be_hidden()
    assert room.bounding_box()['width'] > 1920 * .7
    assert page.locator('.room-header').bounding_box()['height'] < 70
    page.locator('#roomSetupToggle').click()
    expect(page.locator('#roomSetup')).to_be_visible()
    page.get_by_label('Room message', exact=True).fill('@alpha Hello')
    page.get_by_role('button', name='Send to room', exact=True).click()
    expect(page.locator('#roomSetup')).to_be_hidden()
    expect(page.locator('#roomSetupToggle')).to_have_attribute('aria-expanded', 'false')
    expect(page.locator('#roomThread')).to_contain_text('NEW_POINT_alpha')
    out = Path(os.environ.get('ARENA_TEST_ARTIFACTS', 'test-results'))
    out.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(out / 'room-space-desktop.png'))
    for width in (320, 390, 768):
        page.set_viewport_size({'width': width, 'height': 900})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        expect(page.locator('#chatTitle')).to_be_visible()
        assert page.locator('#main > header').bounding_box()['height'] < 60
        expect(page.get_by_label('Room message', exact=True)).to_be_in_viewport()
        expect(page.get_by_label('Room message', exact=True)).to_have_attribute('placeholder', 'Message the room')
        assert page.locator('#roomThread').bounding_box()['height'] > 900 * .5
    page.set_viewport_size({'width': 390, 'height': 900})
    page.screenshot(path=str(out / 'room-space-mobile.png'))
    page.locator('#moreMenuToggle').click()
    page.locator('#roomMenuSettings').click()
    expect(page.locator('#roomSetup')).to_be_visible()


def test_room_svg_is_visual_collapsible_and_safe(page, arena):
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'artist'}).json()
    assert arena.post(f'/api/rooms/{rid}/participants', {'slug': 'artist', 'profile_id': profile['id'], 'role': 'artist'}).status_code == 200
    page.evaluate('(id)=>{localStorage.setItem("tqa.room.id",id);localStorage.setItem("tqa.room.mode","true")}', rid)
    page.reload()
    page.get_by_label('Room message', exact=True).fill('@artist FENCED SVG red')
    page.get_by_role('button', name='Send to room', exact=True).click()
    answer = page.locator('.room-message[data-kind=model]')
    for restore in (False, True):
        if restore:
            page.reload()
        img = answer.locator('.room-drawing img')
        expect(img).to_be_visible()
        expect(img).to_have_attribute('src', __import__('re').compile('data:image/svg\\+xml;'))
        page.wait_for_function('document.querySelector(".room-drawing img")?.naturalWidth > 0')
        expect(answer.locator('pre')).not_to_be_visible()
        answer.get_by_text('SVG source', exact=True).click()
        expect(answer.locator('pre')).to_be_visible()
    expect(page.locator('#roomStatus')).to_have_text('Ready')
    page.get_by_label('Room message', exact=True).fill('@artist another answer')
    page.get_by_role('button', name='Send to room', exact=True).click()
    expect(page.locator('.room-message[data-kind=model]')).to_have_count(2)
    expect(page.locator('#roomStatus')).to_have_text('Ready')
    expect(page.locator('.room-message[data-kind=model]').first.locator('pre')).to_be_visible()
    # Exercise the actual static renderer with hostile SVG, without routing any app API.
    result = page.evaluate('''()=>{
      const s=safeRoomSvg('<svg xmlns="http://www.w3.org/2000/svg" onload="window.raceXss=1"><script>window.raceXss=1</script><foreignObject><div>unsafe</div></foreignObject><image href="https://invalid.test/tracker"/><style>@import url(https://invalid.test/x)</style><rect width="20" height="20" fill="url(https://invalid.test/y)"/><text>Safe</text></svg>');
      return {src:s.src, bad:safeRoomSvg('<!DOCTYPE svg [<!ENTITY x "bad">]><svg/>'), unfinished:safeRoomSvg('<svg>')};
    }''')
    assert all(token not in result['src'] for token in ('script', 'foreignObject', 'image', 'style', 'onload', 'invalid.test'))
    assert 'Safe' in result['src']
    assert result['bad'] is None and result['unfinished'] is None
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


def test_room_tool_trace_is_collapsed_and_restored(page, arena):
    rid = room_with_profile(arena, ['web_search'])
    page.evaluate('(id)=>{localStorage.setItem("tqa.room.id",id);localStorage.setItem("tqa.room.mode","true")}', rid)
    page.reload()
    page.get_by_label('Room message', exact=True).fill('@reviewer TOOL STRICT_WIRE')
    page.get_by_role('button', name='Send to room', exact=True).click()
    expect(page.locator('.room-message[data-kind="model"] .toolc')).to_be_visible()
    expect(page.locator('#roomStatus')).to_have_text('Ready')
    for restore in (False, True):
        if restore:
            page.reload()
        trace = page.locator('.room-message[data-kind="model"] .toolc')
        expect(trace).to_have_count(1)
        expect(trace.locator('summary')).to_contain_text('Searched the web')
        expect(trace.locator('.citation').first).not_to_be_visible()
        trace.locator('summary').click()
        expect(trace.locator('.citation').first).to_be_visible()


def test_room_markdown_stream_restore_and_mobile(page, arena):
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'writer', 'params': {'thinking': False}}).json()
    assert arena.post(f'/api/rooms/{rid}/participants', {'slug': 'writer', 'profile_id': profile['id'], 'role': 'writer', 'card': {}, 'budget': {'cooldown': 0}}).status_code == 200
    page.evaluate('(id)=>{localStorage.setItem("tqa.room.id",id);localStorage.setItem("tqa.room.mode","true")}', rid)
    page.reload()
    prompt = '@writer SLOW\n\n## Formatted answer\n\n**Important** and `inline`\n\n- First item\n- Second item\n\n| Name | Value |\n| --- | --- |\n| Test | 42 |\n\n```python\nprint("hello")\n```\n\n[Source](https://example.com)\n\n<script>window.roomUnsafe=1</script>'
    page.get_by_label('Room message', exact=True).fill(prompt)
    page.get_by_role('button', name='Send to room', exact=True).click()
    answer = page.locator('.room-message[data-kind="model"]')
    expect(answer.locator('strong')).to_have_text('Important')
    expect(page.locator('#roomStatus')).not_to_have_text('Ready')
    expect(page.locator('#roomStatus')).to_have_text('Ready', timeout=15000)
    for restore in (False, True):
        if restore:
            page.reload()
        expect(answer.locator('h2')).to_have_text('Formatted answer')
        expect(answer.locator('li')).to_have_count(2)
        expect(answer.locator('table td').last).to_have_text('42')
        expect(answer.locator('pre code')).to_have_text('print("hello")\n')
        expect(answer.get_by_role('button', name='Copy', exact=True)).to_have_count(1)
        expect(answer.locator('a')).to_have_attribute('rel', 'noopener noreferrer')
        assert page.evaluate('window.roomUnsafe === undefined')
        expect(answer.locator('script')).to_have_count(0)
        expect(page.locator('.room-message[data-kind="human"]')).to_contain_text('**Important**')
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.screenshot(path='test-results/room-markdown-mobile.png', full_page=True)


def test_room_tag_synthesize_restore(page, arena):
    rid = configured_room(arena, models=('alpha', 'beta', 'gamma'), config={'reply_limit': 0})
    page.evaluate('(id)=>localStorage.setItem("tqa.room.id",id)', rid)
    page.reload()
    page.get_by_role('link', name='Rooms', exact=True).click()
    expect(page.locator('#roomView')).to_be_visible()
    expect(page.locator('#roomMembers')).to_contain_text('@alpha')
    colors = page.locator('#roomMembers span').evaluate_all('(nodes)=>nodes.map(n=>getComputedStyle(n).color)')
    assert len(set(colors)) == 3
    page.get_by_label('Room message', exact=True).fill('@beta Please review the design')
    page.get_by_role('button', name='Send to room', exact=True).click()
    expect(page.locator('#roomThread')).to_contain_text('NEW_POINT_beta')
    expect(page.locator('#roomSynthTop')).to_be_enabled()
    page.locator('#roomSynthTop').click()
    expect(page.locator('.room-message[data-kind="merge"]')).to_contain_text('Synthesis:')
    page.locator('#roomCompact').click()
    expect(page.locator('#roomCompact')).to_have_attribute('aria-pressed', 'true')
    merge = page.locator('.room-message[data-kind="merge"]')
    merge.get_by_role('button', name='Collapse message from alpha').click()
    expect(merge.locator('.room-body')).not_to_be_visible()
    expect(merge.locator('.room-preview')).to_be_visible()
    page.reload()
    expect(page.locator('.room-message[data-kind="merge"]')).to_be_visible()
    expect(merge.locator('.room-body')).not_to_be_visible()
    expect(page.locator('#roomCompact')).to_have_attribute('aria-pressed', 'true')
    merge.get_by_role('button', name='Expand message from alpha').click()
    expect(merge.locator('.room-body')).to_be_visible()
    page.get_by_role('button', name='Collapse all', exact=True).click()
    expect(page.locator('.room-message:not(.is-collapsed)')).to_have_count(0)
    page.get_by_role('button', name='Expand all', exact=True).click()
    expect(page.locator('.room-message.is-collapsed')).to_have_count(0)
    page.screenshot(path=str(Path('test-results/agora-room-desktop.png')), full_page=True)
    page.set_viewport_size({'width': 390, 'height': 844})
    expect(page.get_by_label('Room message', exact=True)).to_be_visible()
    expect(page.locator('#roomSetupToggle')).to_be_hidden()
    expect(page.locator('#roomNew')).to_be_hidden()
    expect(page.locator('#roomDelete')).to_be_hidden()
    expect(page.locator('.room-display-controls')).to_be_hidden()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.screenshot(path=str(Path('test-results/agora-room-mobile.png')), full_page=True)
    page.locator('#moreMenuToggle').click()
    expect(page.locator('#roomMenuSettings')).to_be_visible()
    page.keyboard.press('Escape')
    go(page, 'chat')
    expect(page.locator('#grid')).to_be_visible()


@pytest.mark.parametrize('width', [1440, 390])
def test_room_create_add_person_and_settings(page, arena, width):
    page.set_viewport_size({'width': width, 'height': 844})
    page.goto(arena.url + '/?view=room')
    page.locator('#roomThread').get_by_role('button', name='New room').click()
    dialog = page.get_by_role('dialog', name='New room')
    first, second = (dialog.get_by_role('group', name=f'Person {n}') for n in (1, 2))
    expect(second.get_by_role('combobox', name='Model')).to_have_value('m:fixture|fixture-vision')  # not twice the same model
    assert first.get_by_label('Name', exact=True).input_value() != second.get_by_label('Name', exact=True).input_value()
    first.get_by_label('Name', exact=True).fill('Planner')
    second.get_by_label('Name', exact=True).fill('planner')
    dialog.get_by_role('button', name='Create room').click()
    expect(dialog.get_by_role('alert')).to_contain_text('Give each person a different name.')
    second.get_by_label('Name', exact=True).fill('Code Critic')
    second.get_by_label('Role (optional)').fill('Finds mistakes')
    second.get_by_role('radio', name='Lead').check()
    dialog.get_by_label('Room name (optional)').fill('Release check')
    dialog.get_by_role('button', name='Create room').click()
    expect(dialog).to_have_count(0)
    expect(page.locator('#chatTitle')).to_have_text('Release check')
    expect(page.get_by_label('Room message', exact=True)).to_be_focused()
    expect(page.locator('#roomMembers')).to_contain_text('@code-critic')
    page.locator('#roomQuickAdd').click()
    person = page.get_by_role('dialog', name='Add a person')
    person.get_by_label('Name', exact=True).fill('Tester 2')
    expect(person).to_contain_text('Write @tester-2 in a message')
    person.get_by_role('button', name='Add person').click()
    expect(page.locator('#roomMembers')).to_contain_text('@tester-2')
    page.locator('#moreMenuToggle').click()
    page.locator('#roomMenuSettings').click()
    page.get_by_role('tab', name='Rules', exact=True).click()
    expect(page.get_by_label('Who writes the summary')).to_have_value('code-critic')
    page.get_by_role('group', name='Replies between models', exact=True).get_by_role('button', name='Off', exact=True).click()
    expect(page.locator('#roomSettingsHint')).to_have_text('Settings saved')  # without a Save button
    expect(page.locator('#roomLimit')).to_have_value('0')
    page.get_by_role('button', name='Close room settings').click()
    page.get_by_label('Room message', exact=True).fill('@tester-2 code review')
    page.get_by_role('button', name='Send to room', exact=True).click()
    expect(page.locator('.room-message[data-author="tester-2"]')).to_contain_text('code review')
    room = arena.get('/api/rooms').json()['rooms'][0]
    assert {p['slug']: p['role'] for p in room['participants']} == {'planner': 'contributor', 'code-critic': 'Finds mistakes', 'tester-2': ''}


def test_new_room_takes_over_people_and_rules(page, arena):
    rid = configured_room(arena, models=('alpha', 'beta'), config={'speakers': 3, 'reply_limit': 5})
    page.goto(arena.url + '/?room=' + rid)
    expect(page.locator('#roomMembers')).to_contain_text('@beta')
    page.get_by_role('button', name='New room', exact=True).click()
    page.get_by_role('dialog', name='New room').get_by_role('button', name='Create room').click()
    page.wait_for_function('id => localStorage.getItem("tqa.room.id") !== id', arg=rid)
    old, new = arena.get('/api/rooms/' + rid).json(), arena.get('/api/rooms/' + page.evaluate('localStorage.getItem("tqa.room.id")')).json()
    keep = ('slug', 'profile_id', 'role', 'card', 'budget', 'pinned')
    assert [[p[k] for k in keep] for p in new['participants']] == [[p[k] for k in keep] for p in old['participants']]
    assert (new['settings']['speakers'], new['settings']['reply_limit'], new['messages']) == (3, 5, [])


def test_room_mobile_menu_entry(page, arena):
    configured_room(arena, models=('alpha',))
    page.set_viewport_size({'width':360,'height':844})
    assert page.locator('header').bounding_box()['height'] <= 58
    go(page, 'room')
    expect(page.locator('#roomView')).to_be_visible()


def test_password_login_then_room_stream_and_lock(page, arena):
    rid = configured_room(arena, models=('alpha',), config={'reply_limit': 0})
    password = 'browser fixture password only'
    assert arena.post('/api/auth/setup', {'username': 'owner', 'password': password}).status_code == 200
    page.evaluate('(id)=>{localStorage.setItem("tqa.room.id",id);localStorage.setItem("tqa.room.mode","true")}', rid)
    page.reload()
    dialog = page.get_by_role('dialog', name='Sign in to tqArena', exact=True)
    expect(dialog).to_be_visible()
    dialog.get_by_label('Username', exact=True).fill('owner')
    dialog.get_by_label('Password', exact=True).fill(password)
    dialog.get_by_role('button', name='Sign in', exact=True).click()
    expect(dialog).not_to_be_visible()
    expect(page.locator('#roomMembers')).to_contain_text('@alpha')
    page.get_by_label('Room message', exact=True).fill('@alpha authenticated check')
    page.get_by_role('button', name='Send to room', exact=True).click()
    expect(page.locator('#roomThread')).to_contain_text('NEW_POINT_alpha')
    expect(page.locator('#roomStatus')).to_have_text('Ready')
    go(page, 'settings', 'privacy')
    page.get_by_role('button', name='Sign out', exact=True).click()
    expect(page.get_by_role('dialog',name='Sign in to tqArena',exact=True)).to_be_visible()
    assert arena.get('/api/rooms').status_code == 401


def test_room_drafts_follow_the_room_and_survive_reload(page, arena):
    first = arena.post('/api/rooms', {}).json()['id']
    second = arena.post('/api/rooms', {}).json()['id']
    page.goto(arena.url + '/?room=' + first)
    prompt = page.get_by_label('Room message', exact=True)
    prompt.fill('Unsent first room draft')
    open_listed(page, second)
    expect(prompt).to_have_value('')
    prompt.fill('Unsent second room draft')
    page.reload()
    expect(prompt).to_have_value('Unsent second room draft')
    open_listed(page, first)
    expect(prompt).to_have_value('Unsent first room draft')
    # A real rejected request must leave the draft intact (no participants).
    page.get_by_role('button', name='Send to room', exact=True).click()
    expect(page.locator('#roomStatus')).not_to_have_text('Ready')
    expect(prompt).to_have_value('Unsent first room draft')
    page.reload()
    expect(prompt).to_have_value('Unsent first room draft')


def test_room_stream_does_not_pull_reader_to_bottom(page, arena):
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'writer'}).json()
    assert arena.post(f'/api/rooms/{rid}/participants', {'slug': 'writer', 'profile_id': profile['id']}).status_code == 200
    page.goto(arena.url + '/?room=' + rid)
    page.get_by_label('Room message', exact=True).fill('@writer LONG')
    page.get_by_role('button', name='Send to room', exact=True).click()
    expect(page.locator('.room-message[data-kind=model]')).to_be_visible()
    expect(page.locator('#roomStatus')).to_have_text('Ready', timeout=30000)
    thread = page.locator('#roomThread')
    assert thread.evaluate('(t)=>t.scrollHeight>t.clientHeight+100')
    thread.evaluate('(t)=>{t.scrollTop=0;t.dispatchEvent(new Event("scroll"))}')
    expect(page.get_by_role('button', name='Jump to latest', exact=True)).to_be_visible()
    assert arena.post(f'/api/rooms/{rid}/messages', {'content': '@writer SLOW another reply'}).status_code == 202
    expect(page.locator('.room-message[data-kind=human]')).to_have_count(2)
    expect(page.locator('#roomStatus')).to_have_text('Ready', timeout=30000)
    assert thread.evaluate('(t)=>t.scrollTop') < 5
    page.get_by_role('button', name='Jump to latest', exact=True).click()
    expect(page.locator('#roomJump')).not_to_be_visible()
    assert thread.evaluate('(t)=>t.scrollHeight-t.clientHeight-t.scrollTop') < 5
