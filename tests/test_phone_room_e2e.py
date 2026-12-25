"""A Room on a phone: one line at the top, a message box of one line that opens on a tap, and a thread that follows the finger."""
import pytest
from playwright.sync_api import expect

from test_room_agents_e2e import call

pytestmark = pytest.mark.e2e


@pytest.fixture
def phone(browser, arena):
    context = browser.new_context(viewport={'width': 412, 'height': 780}, has_touch=True, is_mobile=True, device_scale_factor=2)
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    yield page
    context.close()
    assert errors == []


def task_room(arena, messages=14):
    key = arena.post('/api/loom/agents', {'name': 'helper', 'runtime': 'rest', 'rooms': '*'}).json()['key']
    rid = call(arena, key, 'create_task', title='Christmas release', goal='Ship it', idempotency_key='t1')['id']
    for n in range(messages):
        call(arena, key, 'add_task_comment', task_id=rid, body=f'Note {n}\n\n' + 'A line of text that is long enough to wrap on a phone. ' * 4, idempotency_key=f'c{n}')
    arena.put(f'/api/rooms/{rid}/agents/helper', {})
    return key, rid


def drag(page, dy, steps=24):
    """A slow finger: small moves, one after the other."""
    cdp = page.context.new_cdp_session(page)
    x, y = 200, 380
    cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': x, 'y': y}]})
    for n in range(1, steps + 1):
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchMove', 'touchPoints': [{'x': x, 'y': y + dy * n / steps}]})
        page.wait_for_timeout(16)
    page.wait_for_timeout(150)
    cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
    page.wait_for_timeout(300)


def test_the_thread_follows_a_slow_finger(phone, arena):
    key, rid = task_room(arena)
    phone.add_init_script("try { localStorage.setItem('tqa.thread.view', 'quiet') } catch {}")  # all messages in full: enough to scroll
    phone.goto(arena.url + '/?room=' + rid)
    expect(phone.locator('.room-message')).to_have_count(14)
    top = lambda: phone.locator('#roomThread').evaluate('t => t.scrollTop')
    gap = lambda: phone.locator('#roomThread').evaluate('t => t.scrollHeight - t.clientHeight - t.scrollTop')
    phone.wait_for_timeout(300)
    assert gap() < 2
    drag(phone, 60)
    assert gap() > 30, 'pulled back to the end'
    here = top()
    call(arena, key, 'add_task_comment', task_id=rid, body='New while you read', idempotency_key='late')
    expect(phone.locator('.room-message')).to_have_count(15)
    assert abs(top() - here) < 3
    drag(phone, 200)
    expect(phone.locator('#roomJump')).to_be_visible()
    phone.locator('#roomJump').tap()
    assert gap() < 2


def test_one_line_at_the_top_and_one_for_the_message(phone, arena):
    _, rid = task_room(arena)
    phone.goto(arena.url + '/?room=' + rid)
    expect(phone.locator('#chatTitle')).to_have_text('Christmas release')
    thread, header = phone.locator('#roomThread').bounding_box(), phone.locator('header').bounding_box()
    assert thread['y'] - header['y'] - header['height'] < 16
    box, field = phone.locator('#roomComposer'), phone.get_by_label('Room message', exact=True)
    expect(phone.locator('#roomAgentsLine')).to_be_visible()
    expect(phone.locator('#roomAgentsLine')).to_contain_text('@helper')
    closed = box.bounding_box()
    assert closed['height'] <= 60
    plus, send = phone.locator('#roomPlus').bounding_box(), phone.locator('#roomSend').bounding_box()
    assert abs(plus['y'] - send['y']) < 4 and plus['x'] < field.bounding_box()['x'] < send['x']
    field.tap()
    expect(box).to_have_class('open')
    assert box.bounding_box()['height'] > closed['height'] + 40
    phone.wait_for_function('(t => t.scrollHeight - t.clientHeight - t.scrollTop < 2)(document.getElementById("roomThread"))')
    for name, was in (('#roomPlus', plus), ('#roomSend', send)):
        now = phone.locator(name).bounding_box()
        assert abs(now['x'] - was['x']) < 2 and abs(now['y'] - was['y']) < 2  # nothing moves away under the finger
    field.fill('Good evening')
    phone.locator('#roomSend').tap()
    expect(phone.locator('#roomThread')).to_contain_text('Good evening')
    expect(box).not_to_have_class('open')  # sent: back to one line
    field.tap()
    expect(box).to_have_class('open')
    phone.locator('#roomThread').tap(position={'x': 5, 'y': 60})
    expect(box).not_to_have_class('open')
    assert abs(box.bounding_box()['height'] - closed['height']) < 2
    assert phone.evaluate('document.documentElement.scrollWidth') <= 412


def test_the_room_menu_adds_a_person(phone, arena):
    _, rid = task_room(arena, 1)
    phone.goto(arena.url + '/?room=' + rid)
    phone.get_by_role('button', name='Room menu').tap()
    phone.get_by_role('menuitem', name='Add person').tap()
    expect(phone.locator('#personDialog')).to_be_visible()


def test_a_conversation_has_the_same_one_line_box(phone, arena):
    phone.goto(arena.url + '/')
    box, field = phone.locator('#mainComposer'), phone.locator('#prompt')
    expect(phone.locator('#composerModel')).to_be_visible()  # a new chat: choose the model first
    field.fill('Hello')
    phone.locator('#send').tap()
    expect(phone.locator('.chat-welcome')).to_have_count(0)
    expect(phone.locator('#send')).to_be_visible()
    phone.locator('header').tap(position={'x': 200, 'y': 4})
    expect(box).not_to_have_class('comp open')
    assert box.bounding_box()['height'] <= 60
    plus = phone.locator('#toolMenuToggle').bounding_box()
    field.tap()
    expect(phone.locator('#composerModel')).to_be_visible()
    now = phone.locator('#toolMenuToggle').bounding_box()
    assert abs(now['x'] - plus['x']) < 2 and abs(now['y'] - plus['y']) < 2
    phone.locator('#composerModel').tap()  # still open while you use its buttons
    expect(phone.locator('#quickModels')).to_be_visible()
