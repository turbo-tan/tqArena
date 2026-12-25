"""One long conversation in three views, in a Room and in a task, on a phone and on a wide screen."""
import re

import httpx
import pytest
from playwright.sync_api import expect

from test_loom import agent, ok, verb

pytestmark = pytest.mark.e2e
PHONE, DESKTOP = {'width': 390, 'height': 844}, {'width': 1280, 'height': 900}
VIEWS = {'topic': 'By topic', 'quiet': 'Quiet lines', 'newest': 'Newest open'}


@pytest.fixture
def talk(arena):
    """The same talk in a Room and in a task: two questions, twelve answers."""
    key = agent(arena, 'maple')['key']
    room = arena.post('/api/rooms', {'settings': {}}).json()['id']
    httpx.patch(f'{arena.url}/api/rooms/{room}', json={'summary': 'Shop'}, timeout=10)
    arena.put(f'/api/rooms/{room}/agents/maple', {})
    task = ok(verb(arena, key, 'create_task', title='Shop task', goal='G', idempotency_key='t'))['id']
    for rid in (room, task):
        n = 0
        for question in ('First question', 'Second question'):
            assert arena.post(f'/api/rooms/{rid}/comment', {'content': question}).status_code == 201
            for _ in range(6):
                n += 1
                say(arena, key, rid, f'Answer {n}')
    return key, room, task


def say(arena, key, rid, body):
    """In a Room or in a task."""
    done = verb(arena, key, 'send_message', room=rid, body=body)
    ok(done if done.status_code == 200 else verb(arena, key, 'add_task_comment', task_id=rid, body=body, idempotency_key=rid + body))


def show(page, arena, talk, kind, size, view='topic', extra=''):
    page.set_viewport_size(size)
    page.evaluate("view => { localStorage.setItem('tqa.thread.view', view); localStorage.removeItem('tqa.room.seen'); }", view)
    page.goto(f'{arena.url}/?{kind}={talk[1 if kind == "room" else 2]}{extra}')
    box = page.locator('#roomThread') if kind == 'room' else page.frame_locator('#loomFrame').locator('.messages')
    expect(box.locator('article').get_by_text('Answer 12', exact=True)).to_be_visible()
    # The first list has been read, so what comes now is new.
    page.wait_for_function("localStorage.getItem('tqa.room.seen')")
    return box


def answers(box):
    """The answers that can be read, and nothing else."""
    return box.locator('article').evaluate_all(
        "all => all.filter(a => !a.hasAttribute('hidden')).map(a => (a.textContent.match(/(Answer|News) \\d+|(First|Second) question/) || [''])[0])")


def menu(page, kind, size, item):
    if size is PHONE:
        page.locator('#moreMenuToggle').click()
        page.locator('#moreView').get_by_text(item, exact=True).click()
    else:
        root = page.locator('#roomView') if kind == 'room' else page.frame_locator('#loomFrame').locator('#view')
        root.locator('.tv-view').click()
        (page if kind == 'room' else page.frame_locator('#loomFrame')).locator('.menu:popover-open').get_by_text(item, exact=True).click()


EVERY = ['First question', *[f'Answer {n}' for n in range(1, 7)], 'Second question', *[f'Answer {n}' for n in range(7, 13)]]
FOLDED = {'topic': ['First question', 'Second question', 'Answer 11', 'Answer 12'], 'quiet': EVERY, 'newest': ['Answer 12']}


@pytest.mark.parametrize('size', [PHONE, DESKTOP], ids=['phone', 'desktop'])
@pytest.mark.parametrize('kind', ['room', 'task'])
def test_each_view_folds_its_own_part_and_expand_all_shows_everything(page, arena, talk, kind, size):
    box = show(page, arena, talk, kind, size)
    for view, label in VIEWS.items():
        menu(page, kind, size, label)
        expect(box).to_have_attribute('data-view', view)
        assert answers(box) == FOLDED[view]
        menu(page, kind, size, 'Expand all')
        assert answers(box) == EVERY
        menu(page, kind, size, 'Collapse all')
        assert answers(box) == FOLDED[view]
    page.reload()
    expect(box).to_have_attribute('data-view', 'newest')  # it is remembered
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('view', VIEWS)
@pytest.mark.parametrize('kind', ['room', 'task'])
def test_nothing_unread_is_ever_folded(page, arena, talk, kind, view):
    key, rid = talk[0], talk[1 if kind == 'room' else 2]
    show(page, arena, talk, kind, PHONE, view)
    page.goto(arena.url + '/?view=chat')
    news = [f'News {n}' for n in range(1, 11)]
    for text in news:
        say(arena, key, rid, text)
    page.goto(f'{arena.url}/?{kind}={rid}')
    box = page.locator('#roomThread') if kind == 'room' else page.frame_locator('#loomFrame').locator('.messages')
    expect(box.locator('article').get_by_text('News 10', exact=True)).to_be_visible()
    assert [a for a in answers(box) if a.startswith('News')] == news
    expect(box.locator('.tv-new')).to_have_count(1)
    assert box.locator('.tv-new').evaluate('line => line.nextElementSibling.textContent').count('News 1')
    menu(page, kind, PHONE, 'Collapse all')
    assert [a for a in answers(box) if a.startswith('News')] == news
    # What arrives while the page is open stays open too.
    say(arena, key, rid, 'News 11')
    expect(box.locator('article').get_by_text('News 11', exact=True)).to_be_visible()
    assert [a for a in answers(box) if a.startswith('News')] == [*news, 'News 11']


@pytest.mark.parametrize('view', VIEWS)
@pytest.mark.parametrize('kind', ['room', 'task'])
def test_a_link_to_a_message_and_the_search_open_its_fold(page, arena, talk, kind, view):
    rid = talk[1 if kind == 'room' else 2]
    wanted = next(m['id'] for m in arena.get(f'/api/rooms/{rid}').json()['messages'] if m['content'] == 'Answer 3')
    box = show(page, arena, talk, kind, PHONE, view, '&message=' + wanted)
    found = box.locator('article', has_text=re.compile(r'Answer 3(?!\d)'))
    expect(found).to_be_in_viewport()
    expect(found).to_have_class(re.compile('tv-target'))
    assert 'Answer 3' in answers(box)
    # The search of the browser: it tells the page which folded message it has found.
    hidden = box.locator('article[hidden]').first
    if hidden.count():
        name = hidden.evaluate("a => { a.dispatchEvent(new Event('beforematch', {bubbles: true})); return a.textContent.match(/Answer \\d+|(First|Second) question/)[0]; }")
        assert name in answers(box)


@pytest.mark.parametrize('kind', ['room', 'task'])
def test_another_view_keeps_the_place(page, arena, talk, kind):
    for n in range(20, 50):
        say(arena, talk[0], talk[1 if kind == 'room' else 2], f'Answer {n}\n\n' + 'A line that is long enough to wrap. ' * 6)
    page.set_viewport_size(PHONE)
    page.evaluate("localStorage.setItem('tqa.thread.view', 'quiet'); localStorage.removeItem('tqa.room.seen')")
    page.goto(f'{arena.url}/?{kind}={talk[1 if kind == "room" else 2]}')
    box = page.locator('#roomThread') if kind == 'room' else page.frame_locator('#loomFrame').locator('.messages')
    middle = box.locator('article', has_text='Answer 34')
    middle.evaluate("a => a.scrollIntoView({block: 'start'})")
    page.wait_for_timeout(200)
    was = middle.bounding_box()['y']
    menu(page, kind, PHONE, 'Expand all')
    for label in ('By topic', 'Quiet lines', 'Newest open', 'Quiet lines'):
        menu(page, kind, PHONE, label)
        page.wait_for_timeout(150)
    assert abs(middle.bounding_box()['y'] - was) < 60


@pytest.mark.parametrize('kind', ['room', 'task'])
def test_the_way_down_counts_what_is_new_and_covers_no_text(page, arena, talk, kind):
    key, rid = talk[0], talk[1 if kind == 'room' else 2]
    for n in range(20, 40):
        say(arena, key, rid, f'Answer {n}\n\n' + 'A line that is long enough to wrap. ' * 6)
    page.set_viewport_size(PHONE)
    page.evaluate("localStorage.setItem('tqa.thread.view', 'quiet'); localStorage.removeItem('tqa.room.seen')")
    page.goto(f'{arena.url}/?{kind}={rid}')
    root = page if kind == 'room' else page.frame_locator('#loomFrame')
    box = root.locator('#roomThread' if kind == 'room' else '.messages')
    box.locator('article', has_text='Answer 22').evaluate("a => a.scrollIntoView({block: 'start'})")
    say(arena, key, rid, 'News 1')
    say(arena, key, rid, 'News 2')
    down = root.get_by_role('button', name='Jump to latest, 2 new')
    expect(down).to_be_visible()
    at = down.bounding_box()
    assert at['x'] + at['width'] > 330 and at['height'] >= 44
    if kind == 'room':
        assert at['y'] >= box.bounding_box()['y'] + box.bounding_box()['height']
    down.click()
    expect(box.locator('article').get_by_text('News 2', exact=True)).to_be_in_viewport()
    expect(down).to_have_count(0)


def test_sections_start_at_a_question_a_result_and_a_pause(page, arena):
    page.goto(arena.url)
    sections = page.evaluate('''() => {
      const all = [], add = (id, minute, more = {}) => all.push({id, seq: all.length + 1, at: minute * 60, text: id, ...more});
      add("q1", 0, {mine: true}); add("a1", 1); add("s1", 2, {step: true}); add("s2", 3, {step: true}); add("a2", 4);
      add("taken", 5, {step: true, change: true}); add("work", 5, {step: true, change: true}); add("a3", 6);
      add("result", 7, {change: true}); add("a4", 8); add("late", 28);
      for (let n = 0; n < 8; n++) add("x" + n, 29);
      return arenaThread.group(all).map(({head, rest}) => [head, rest].map(runs => runs.map(run => run.items.map(item => item.id).join("+")).join(" ")));
    }''')
    assert sections == [['q1', 'a1 s1+s2 a2'], ['taken+work', 'a3'], ['result', 'a4'], ['', 'late x0 x1 x2 x3 x4 x5'], ['', 'x6 x7']]


def test_a_task_shows_what_happened_to_it(page, arena, talk):
    key, task = talk[0], talk[2]
    ok(verb(arena, key, 'claim_task', task_id=task))
    box = show(page, arena, talk, 'task', PHONE)
    expect(box.locator('.tv-event')).to_contain_text(['Taken'])


def test_the_steps_of_a_room_are_one_line(page, arena):
    page.goto(arena.url)
    result = page.evaluate('''() => {
      const box = document.createElement("div"); box.style.cssText = "position:fixed;inset:0"; document.body.append(box);
      const thread = arenaThread.attach(box), item = (id, seq, more) => { const node = document.createElement("article"); node.textContent = id; return {id, seq, at: seq, text: id, name: "Maple", node, ...more}; };
      thread.draw([item("q", 1, {mine: true}), item("read file", 2, {step: true}), item("run tests", 3, {step: true}), item("answer", 4)]);
      const shown = () => [...box.children].filter(n => !n.hidden).map(n => n.textContent);
      const before = shown(); box.querySelector(".tv-steps").click();
      return [before, shown()];
    }''')
    assert result == [['q', '2 steps: run tests', 'answer'], ['q', '2 steps: run tests', 'read file', 'run tests', 'answer']]


@pytest.mark.parametrize('comes', ['drawing', 'picture'])
def test_what_arrives_right_after_a_move_up_does_not_pull_the_thread_down(page, arena, talk, comes):
    """The browser tells of a move only with the next frame. Here the drawing of the room or a picture comes before that."""
    page.set_viewport_size(PHONE)
    for n in range(20, 40):
        say(arena, talk[0], talk[1], f'Answer {n}\n\n' + 'A line that is long enough to wrap. ' * 6)
    page.evaluate("localStorage.setItem('tqa.thread.view', 'quiet'); localStorage.removeItem('tqa.room.seen')")
    page.goto(f'{arena.url}/?room={talk[1]}')
    thread = page.locator('#roomThread')
    expect(thread).to_contain_text('Answer 39')
    page.wait_for_function("(() => { const t = document.getElementById('roomThread'); return t.scrollTop > 500 && t.scrollHeight - t.clientHeight - t.scrollTop < 2; })()")
    up = "document.getElementById('roomThread').scrollTop = 200"
    if comes == 'picture':
        page.evaluate(up + "; document.getElementById('roomThread').dispatchEvent(new Event('load'))")
    else:
        page.evaluate("async room => { const next = await api('/api/rooms/' + room); " + up + "; showArenaRoom(next); }", talk[1])
    expect(page.locator('#roomJump')).to_be_visible()
    assert thread.evaluate('t => t.scrollTop') < 300
