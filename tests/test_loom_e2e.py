"""Tasks and agents page (static/loom.html) in a browser."""
import re

import pytest
from playwright.sync_api import expect

from conftest import go

pytestmark = pytest.mark.e2e


@pytest.mark.critical
def test_workspace_links_switch_tabs_without_reloading_chat(page, arena):
    page.goto(arena.url + '/?view=chat')
    page.locator('#prompt').fill('Keep this draft')
    page.evaluate("location.hash = 'loom-memory'")
    frame = page.frame_locator('#loomFrame')
    expect(frame.get_by_role('textbox', name='Search memory')).to_be_visible()
    page.evaluate("location.hash = 'loom'")
    expect(frame.get_by_role('button', name='New task', exact=True)).to_be_visible()
    page.locator('#workspaceChat').click()
    expect(page.locator('#prompt')).to_have_value('Keep this draft')


@pytest.mark.critical
def test_memory_search_marks_literal_matches(page, arena, monkeypatch):
    from test_loom import agent, finish, ok, project_commit, task_room

    commit = project_commit(arena, monkeypatch, 'Shelf')
    ok(arena.put('/api/loom/memory', {'provider': 'builtin'}))
    worker = agent(arena, 'memory-check')['key']
    task = task_room(arena, title='Copper Lighthouse notes', owner='memory-check', project='Shelf')
    finish(arena, worker, task, 'Keep <em>literal tags</em> as text. Copper alloys differ from microcopper. Model S25+.', commit)

    page.goto(arena.url + '/loom#memory')
    query = page.get_by_role('textbox', name='Search memory')
    query.fill('cOpPeR lighthouse')
    query.press('Enter')
    marks = page.locator('mark')
    expect(marks).to_have_text(['Copper Lighthouse', 'Copper'])
    expect(page.get_by_text('Text match', exact=True)).to_be_visible()
    expect(page.get_by_text('<em>literal tags</em>', exact=False)).to_be_visible()
    expect(page.locator('.memory-result em')).to_have_count(0)

    query.fill('alloy')  # The built-in provider can return a substring match.
    page.get_by_role('button', name='Search', exact=True).click()
    expect(page.get_by_text('Copper alloys differ', exact=False)).to_be_visible()
    expect(marks).to_have_count(0)
    expect(page.get_by_text('Related result', exact=True)).to_be_visible()

    query.fill('S25+')
    query.press('Enter')
    expect(marks).to_have_text(['S25+'])


@pytest.mark.critical
def test_local_model_agent_needs_a_profile(page, arena):
    assert arena.get('/api/profiles').json()['profiles'] == []
    posts = []
    page.on('request', lambda r: posts.append(r.post_data) if r.method == 'POST' and r.url.endswith('/api/loom/agents') else None)
    page.goto(arena.url + '/loom')
    page.get_by_role('tab', name='Agents', exact=True).click()
    page.get_by_role('button', name='Add an agent').click()
    tile = page.get_by_role('radio', name='Local model')
    expect(tile).to_be_disabled()
    expect(page.locator('.wizard')).to_contain_text('save a model profile first')
    expect(page.get_by_role('link', name='Open model profiles')).to_have_attribute('href', '/?view=settings&section=profiles')
    tile.click(force=True)
    expect(tile).to_have_attribute('aria-checked', 'false')
    page.get_by_role('radio', name='Claude Code').click()
    expect(page.locator('.wizard .code pre')).to_have_count(0)
    assert not any(p and '"profile_id"' in p for p in posts)


def test_local_model_agent_is_created_from_a_profile(page, arena):
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Helper model'}).json()
    page.goto(arena.url + '/loom')
    page.get_by_role('tab', name='Agents', exact=True).click()
    page.get_by_role('button', name='Add an agent').click()
    expect(page.get_by_role('radio', name='Local model')).to_be_enabled()
    page.get_by_role('radio', name='Local model').click()
    page.get_by_role('button', name='Create agent').click()
    expect(page.locator('.wizard')).to_contain_text('runs on Helper model')
    agents = arena.get('/api/loom/agents').json()['agents']
    assert [(a['runtime'], a['profile_id']) for a in agents] == [('model', profile['id'])]


@pytest.mark.critical
@pytest.mark.parametrize('fleet_slots', [False, True])
def test_new_task_budget_and_gpu_picker_use_current_configuration(page, arena, monkeypatch, fleet_slots):
    monkeypatch.setenv('TQ_ARENA_FLEET_SLOTS', '1' if fleet_slots else '0')
    monkeypatch.setenv('TQ_ARENA_FLEET_MACHINES', '{"test-gpu":"127.0.0.1"}')
    arena.restart()
    page.goto(arena.url + '/loom')
    page.get_by_role('button', name='New task', exact=True).click()
    page.get_by_text('Built-in worker limits', exact=True).click()
    gpu = page.get_by_label('GPU reservation')
    expect(gpu.locator('option')).to_have_text(['None', 'test-gpu'] if fleet_slots else ['None'])
    if fleet_slots:
        gpu.select_option('test-gpu')
    else:
        expect(gpu).to_be_disabled()
    page.get_by_label('Title', exact=True).fill('Verify the task form')
    page.get_by_label('Goal (what done looks like)', exact=True).fill('Save the worker budget')
    page.get_by_label('Output tokens').fill('2048')
    page.get_by_role('button', name='Create task', exact=True).click()
    expect(page.get_by_text('Verify the task form', exact=True)).to_be_visible()
    task = arena.get('/api/loom/tasks').json()['tasks'][0]
    card = arena.get(f"/api/rooms/{task['id']}/task").json()
    assert card['worker_budget']['tokens'] == 2048
    assert card['worker_budget'].get('gpu_machine') == ('test-gpu' if fleet_slots else None)


@pytest.mark.critical
def test_mobile_project_filter_and_primary_task_action(page, arena):
    from test_loom import task_room

    task_room(arena, title='Check launch', project='Launch')
    task_room(arena, title='Check rollback', project='Operations')
    page.set_viewport_size({'width': 360, 'height': 640})
    page.goto(arena.url + '/loom')
    expect(page.get_by_role('button', name='New task', exact=True)).to_be_in_viewport()
    page.get_by_role('button', name='Tasks menu').click()
    page.get_by_role('menuitemradio', name='Launch (1)').click()
    expect(page.get_by_role('button', name='Check launch', exact=False)).to_be_visible()
    expect(page.get_by_role('button', name='Check rollback', exact=False)).to_have_count(0)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.critical
def test_task_links_open_the_same_card_and_evidence(page, arena):
    from test_loom import agent, ok, task_room, verb

    task = task_room(arena, title='Review the demo')
    reviewer = agent(arena, 'reviewer')['key']
    ok(verb(arena, reviewer, 'claim_task', task_id=task))
    ok(verb(arena, reviewer, 'report_gate', task_id=task, passed=True, summary='The attached evidence passed.'))
    page.goto(arena.url + '/loom')
    page.get_by_role('button', name='Review the demo', exact=False).click()
    expect(page.get_by_text('Gate passed: The attached evidence passed.')).to_be_visible()
    assert f'task={task}' in page.url
    page.go_back()
    expect(page.get_by_role('button', name='New task')).to_be_visible()
    page.go_forward()
    expect(page.get_by_text('Gate passed: The attached evidence passed.')).to_be_visible()
    page.reload()
    expect(page.get_by_text('Gate passed: The attached evidence passed.')).to_be_visible()
    page.evaluate("""() => Object.defineProperty(navigator, 'clipboard', {configurable:true,
        value:{writeText: async text => {window.lastCopied = text;}}})""")
    page.get_by_role('button', name='Copy link').click()
    expect(page.get_by_text('Task link copied.', exact=True)).to_be_visible()
    link = page.evaluate('window.lastCopied')
    assert link == arena.url + '/?task=' + task
    page.goto(link)
    frame = page.frame_locator('#loomFrame')
    expect(frame.get_by_text('Gate passed: The attached evidence passed.')).to_be_visible()
    page.reload()
    expect(frame.get_by_text('Gate passed: The attached evidence passed.')).to_be_visible()
    frame.get_by_role('button', name='All tasks').click()
    expect(frame.get_by_role('button', name='Review the demo', exact=False)).to_be_visible()
    expect(frame.get_by_role('button', name='Stop worker')).to_have_count(0)


@pytest.mark.critical
def test_tasks_share_theme_and_workspace_navigation_on_mobile(page, arena):
    page.set_viewport_size({'width': 390, 'height': 844})
    page.goto(arena.url + '/')
    go(page, 'settings', 'appearance')
    page.get_by_role('button', name='Light', exact=True).click()
    page.goto(arena.url + '/loom')  # the page on its own follows the choice made in Settings
    expect(page.locator('html')).to_have_attribute('data-theme', 'light')
    page.reload()
    expect(page.locator('html')).to_have_attribute('data-theme', 'light')
    page.get_by_role('link', name='Back to tqArena').click()
    go(page, 'room')
    expect(page.locator('#roomView')).to_be_visible()
    expect(page.locator('html')).to_have_attribute('data-theme', 'light')
    go(page, 'tasks')
    frame = page.frame_locator('#loomFrame')
    expect(frame.locator('html')).to_have_attribute('data-theme', 'light')
    # A change reaches the open page inside at once.
    page.evaluate("arenaTheme.set({mode: 'dark'})")
    expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
    expect(frame.locator('html')).to_have_attribute('data-theme', 'dark')
    go(page, 'chat')
    expect(page.locator('#loomView')).to_be_hidden()
    expect(page.locator('#workspaceChat')).to_be_hidden()
    expect(page.get_by_label('Message', exact=True)).to_be_visible()
    page.reload()
    expect(page.locator('#loomView')).to_be_hidden()


@pytest.mark.critical
def test_missing_task_offers_a_way_back_to_tasks(page, arena):
    page.goto(arena.url + '/loom?task=' + '0' * 32)
    expect(page.get_by_text('This task is unavailable.')).to_be_visible()
    page.get_by_role('button', name='Back to tasks').click()
    expect(page.get_by_role('button', name='New task')).to_be_visible()


@pytest.mark.critical
def test_task_link_survives_sign_in(page, arena):
    from test_loom import task_room

    task = task_room(arena, title='Vault-protected task')
    password = 'browser fixture password only'
    assert arena.post('/api/auth/setup', {'username': 'owner', 'password': password}).status_code == 200
    page.goto(arena.url + '/loom?task=' + task)
    dialog = page.get_by_role('dialog', name='Sign in to tqArena', exact=True)
    expect(dialog).to_be_visible()
    expect(page.locator('#loomFrame')).not_to_have_attribute('src', re.compile(r'.+'))
    dialog.get_by_label('Username', exact=True).fill('owner')
    dialog.get_by_label('Password', exact=True).fill(password)
    dialog.get_by_role('button', name='Sign in', exact=True).click()
    expect(page.frame_locator('#loomFrame').get_by_text('Vault-protected task', exact=True)).to_be_visible()
    assert f'task={task}' in page.url


@pytest.mark.e2e
def test_projects_can_be_searched_and_pinned_as_tabs(page, arena):
    from test_loom import task_room
    for name in ('Launch', 'Operations', 'Website'):
        task_room(arena, title='Work on ' + name, project=name)
    page.goto(arena.url + '/loom')
    tabs = page.get_by_role('group', name='Pinned projects')
    expect(page.locator('.card')).to_have_count(3)
    expect(tabs).to_have_count(0)
    page.get_by_role('button', name='Project: All projects').click()
    search = page.get_by_role('searchbox', name='Search projects')
    expect(search).to_be_focused()
    search.fill('zzz')
    expect(page.get_by_text('No project with this name.')).to_be_visible()
    search.fill('OPER')
    expect(page.get_by_role('menuitemradio', name='Launch')).to_be_hidden()
    pin = page.get_by_role('menuitemcheckbox', name='Show Operations as a tab')
    pin.click()
    expect(pin).to_have_attribute('aria-checked', 'true')  # pinning keeps the list open
    assert pin.evaluate("node => getComputedStyle(node, '::after').content") == 'none'  # the pin itself shows it, no tick
    search.press('Enter')
    expect(page.locator('.card')).to_have_count(1)
    expect(tabs.get_by_role('button', name='Operations')).to_have_attribute('aria-pressed', 'true')
    page.reload()
    tabs.get_by_role('button', name='Operations').click()
    expect(page.locator('.card')).to_have_count(1)
    tabs.get_by_role('button', name='All', exact=True).click()
    expect(page.locator('.card')).to_have_count(3)
    page.get_by_role('button', name='Project: All projects').click()
    page.get_by_role('menuitemcheckbox', name='Show Operations as a tab').click()
    page.keyboard.press('Escape')
    expect(tabs).to_have_count(0)


@pytest.mark.e2e
def test_messages_are_formatted_and_each_person_has_a_colour(page, arena):
    from test_loom import agent, ok, task_room, verb
    one, two = agent(arena, 'one')['key'], agent(arena, 'two')['key']
    first, second = task_room(arena), task_room(arena)
    text = '1. **Load:** keep `<= 2` calls\n   - one per item\n\nline one\nline two `GET /x/<id>`, <id> stays\n\n<img src=x onerror="window.bad=1"><script>window.bad=1</script>\n\n[site](https://example.test) [bad](javascript:window.bad=1)'
    ok(verb(arena, one, 'add_task_comment', task_id=first, body=text))
    ok(verb(arena, two, 'add_task_comment', task_id=first, body='plain answer'))
    ok(verb(arena, two, 'add_task_comment', task_id=second, body='here I am first'))
    assert arena.post(f'/api/rooms/{first}/comment', {'content': 'my *own* words'}).status_code < 300
    page.goto(arena.url + '/loom?task=' + first)
    message = page.locator('.msg').filter(has_text='Load:')
    expect(message.locator('ol strong')).to_have_text('Load:')
    expect(message.locator('ol ul li')).to_have_text('one per item')
    expect(message.locator('code').first).to_have_text('<= 2')
    assert 'line one\nline two' in message.inner_text() and '<id> stays' in message.inner_text()
    assert message.locator('img,script').count() == 0 and page.evaluate('window.bad') is None
    assert message.locator('.body a').first.get_attribute('rel') == 'noopener noreferrer'
    assert not (message.locator('a', has_text='bad').get_attribute('href') if message.locator('a', has_text='bad').count() else '')
    colour = "n => getComputedStyle(n.querySelector('.by b')).color"
    shades = {name: page.locator('.msg').filter(has=page.locator('.by b', has_text=name)).last.evaluate(colour) for name in ('@one', '@two', 'You')}
    assert len(set(shades.values())) == 3
    page.goto(arena.url + '/loom?task=' + second)
    assert page.locator('.msg').filter(has_text='here I am first').evaluate(colour) == shades['@two']  # the same in every task
