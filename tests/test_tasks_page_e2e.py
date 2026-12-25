"""Tasks page: every step has a way on, and says what is missing."""
import httpx
import pytest
from playwright.sync_api import expect

from test_loom import agent, ok, task_room, verb

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


@pytest.fixture
def owner(page, arena, monkeypatch):
    """Bookings and coding sessions belong to a signed-in owner. This one has no machine yet."""
    monkeypatch.setenv('TQ_ARENA_OPS', '1')
    monkeypatch.delenv('TQ_ARENA_OPS_SEED', raising=False)
    arena.restart()
    with httpx.Client(base_url=arena.url, trust_env=False, timeout=10) as client:
        made = client.post('/api/auth/setup', json={'username': 'owner', 'password': 'tasks page test password'})
        assert made.status_code == 200
        client.headers['X-Arena-CSRF'] = made.json()['csrf']
        page.context.add_cookies([{'name': 'arena_session', 'value': client.cookies['arena_session'], 'url': arena.url}])
        yield client


def test_new_task_lists_the_agents_and_projects(page, arena):
    agent(arena, 'reader')
    task_room(arena, title='First', project='Atlas')
    page.goto(arena.url + '/loom')
    page.get_by_role('button', name='New task', exact=True).click()
    form = page.get_by_role('dialog', name='New task')
    form.get_by_text('More options', exact=True).click()
    owners = form.locator('#ntOwner option').all_inner_texts()
    assert any('reader' in name for name in owners) and '[object' not in ''.join(owners)
    assert 'Atlas' in form.locator('datalist option').evaluate_all('nodes => nodes.map(n => n.value)')
    form.get_by_label('Title').fill('Second')
    form.get_by_label('Goal').fill('A short text')
    form.get_by_role('button', name='Create task').click()
    expect(page.get_by_role('heading', name='Second')).to_be_visible()
    assert 'null' not in page.locator('body').inner_text()


def test_new_task_takes_the_highest_limits_and_not_more(page, arena):
    agent(arena, 'reader')
    page.goto(arena.url + '/loom')
    page.get_by_role('button', name='New task', exact=True).click()
    form = page.get_by_role('dialog', name='New task')
    form.get_by_label('Title').fill('Long page')
    form.get_by_label('Goal').fill('A long web page')
    form.get_by_text('Built-in worker limits', exact=True).click()
    for label, first, highest in (('Steps', '8', 32), ('Seconds', '180', 900), ('Output tokens', '1024', 16384)):
        field = form.get_by_label(label)
        expect(field).to_have_value(first)
        field.fill(str(highest + 1))
        assert not field.evaluate('node => node.checkValidity()')
        field.fill(str(highest))
        assert field.evaluate('node => node.checkValidity()')
    form.get_by_role('button', name='Create task').click()
    expect(page.get_by_role('heading', name='Long page')).to_be_visible()
    task = next(card['id'] for card in ok(arena.get('/api/loom/tasks'))['tasks'] if card['title'] == 'Long page')
    assert ok(arena.get(f'/api/rooms/{task}/task'))['worker_budget'] == {'steps': 32, 'seconds': 900, 'tokens': 16384, 'tier': 1}


def test_blocking_needs_a_reason_and_the_reason_is_kept(page, arena):
    task = task_room(arena, title='Notes')
    page.goto(f'{arena.url}/loom?task={task}')
    page.get_by_role('button', name='Block', exact=True).click()
    dialog = page.get_by_role('dialog', name='Block this task')
    dialog.get_by_role('button', name='Block').click()
    expect(dialog.get_by_role('alert')).to_be_visible()
    assert ok(arena.get(f'/api/rooms/{task}/task'))['state'] != 'blocked'
    dialog.get_by_role('textbox').fill('Which language?')
    dialog.get_by_role('button', name='Block').click()
    expect(dialog).to_be_hidden()
    expect(page.locator('body')).to_contain_text('Which language?')


def test_chat_on_an_agent_opens_its_chat(page, arena):
    agent(arena, 'reader')
    page.goto(arena.url + '/loom')
    page.get_by_role('tab', name='Agents', exact=True).click()
    page.get_by_role('button', name='Chat', exact=True).click()
    expect(page.get_by_role('tab', name='Chat with agents')).to_have_attribute('aria-selected', 'true')
    expect(page.get_by_role('textbox', name='Message to @reader')).to_be_visible()


def test_a_task_without_a_session_says_so(page, arena, owner):
    task = owner.post('/api/rooms', json={'settings': {'reply_limit': 0}}).json()['id']
    assert owner.put(f'/api/rooms/{task}/task', json={'title': 'Notes'}).status_code == 200
    page.goto(f'{arena.url}/loom?task={task}')
    page.get_by_role('button', name='Coding session').click()
    dialog = page.get_by_role('dialog', name='Coding session')
    expect(dialog).to_contain_text('No session linked yet')
    assert 'null' not in dialog.inner_text()


def test_the_calendar_without_machines_leads_to_adding_one(page, arena, owner):
    page.goto(arena.url + '/?view=tasks&section=calendar')
    frame = page.frame_locator('#loomFrame')
    frame.locator('#firstStep').get_by_role('button', name='Add a machine').click()
    frame.get_by_label('Machine name').fill('box-1')
    frame.get_by_role('button', name='Add machine').click()
    expect(frame.locator('table').first).to_contain_text('box-1')
    expect(page.get_by_role('tab', name='Machines')).to_have_attribute('aria-selected', 'true')


def test_a_page_written_in_a_task_opens_beside_it(page, arena):
    key, task = agent(arena, 'maker')['key'], task_room(arena, title='Timer')
    ok(verb(arena, key, 'add_task_comment', task_id=task, body='Here it is.\n\n```html\n<!DOCTYPE html><html><body><h1>Egg timer</h1></body></html>\n```'))
    page.goto(f'{arena.url}/?view=tasks&task={task}')
    frame = page.frame_locator('#loomFrame')
    frame.get_by_role('button', name='Preview').click()
    expect(page.frame_locator('#mFrame').get_by_role('heading', name='Egg timer')).to_be_visible()
    panel, tasks = page.locator('#modal').bounding_box(), page.locator('#loomFrame').bounding_box()
    assert tasks['x'] + tasks['width'] <= panel['x'] + 1, 'the preview covers the task'
    page.locator('#mClose').click()
    expect(page.locator('#modal')).to_be_hidden()
    expect(frame.get_by_text('Here it is.')).to_be_visible()


@pytest.mark.parametrize('width,height', [(1100, 620), (390, 844)])
def test_the_way_down_does_not_cover_a_button(page, arena, width, height):
    """The way to the latest message stands on the thread. A press beside it reaches what is below it."""
    key, task = agent(arena, 'maker')['key'], task_room(arena, title='Egg timer', owner='maker')
    page_text = '\n'.join(f'<p>Line {n}</p>' for n in range(9))
    note = 'A line that is long enough to wrap. ' * 6
    for n in range(4):
        ok(verb(arena, key, 'add_task_comment', task_id=task, body=f'Before {n}\n\n{note}'))
    ok(verb(arena, key, 'add_task_comment', task_id=task, body=f'Here it is.\n\n```html\n<!DOCTYPE html>\n<h1>Egg timer</h1>\n{page_text}\n```'))
    for n in range(8):
        ok(verb(arena, key, 'add_task_comment', task_id=task, body=f'Note {n}\n\n{note}'))
    page.set_viewport_size({'width': width, 'height': height})
    page.add_init_script("localStorage.setItem('tqa.extras', '[\"tasks\"]'); localStorage.setItem('tqa.thread.view', 'quiet')")
    page.goto(f'{arena.url}/?task={task}')
    frame = page.frame_locator('#loomFrame')
    preview, down = frame.get_by_role('button', name='Preview', exact=True), frame.locator('.tv-down button')
    expect(preview).to_be_attached()
    preview.evaluate("b => { b.scrollIntoView({block: 'end'}); }")
    expect(down).to_be_visible()
    at, way = preview.bounding_box(), down.bounding_box()
    assert at['y'] + at['height'] <= way['y'], 'scrolled to, the button stands above the way down'
    # moved by hand it can stand beside it
    preview.evaluate("(b, by) => { let n = b; while (!/auto|scroll/.test(getComputedStyle(n).overflowY) || n.scrollHeight <= n.clientHeight) n = n.parentElement; n.scrollTop -= by; }", way['y'] - at['y'])
    at, way = preview.bounding_box(), down.bounding_box()
    assert abs(at['y'] - way['y']) < 12 and at['x'] + at['width'] < way['x']
    page.mouse.click(at['x'] + at['width'] / 2, at['y'] + at['height'] / 2)
    expect(page.locator('#mFrame')).to_be_visible()
    if width < 600:
        page.locator('#mClose').click()
    down.click()
    expect(frame.get_by_text('Note 7', exact=True)).to_be_in_viewport()
