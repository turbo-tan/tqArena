import re
import time

import httpx
import pytest

from test_backend import chat_events


def pair_of_answers(arena, session, prompt):
    ids = []
    for pane, side in enumerate('ab'):
        _, events = chat_events(arena, prompt, session_id=session, pane_id='blind-' + side, pane=pane)
        ids.append(next(event['run_id'] for event in events if event['type'] == 'done'))
    return ids


def test_comparison_without_a_vote_is_not_a_chat_and_waits_without_names(arena):
    sid, url = 'blind-waiting-trial-one', '/api/compare/waiting'
    a, b = pair_of_answers(arena, sid, 'Which plant likes shade?')
    listed = lambda query='': [chat['id'] for chat in arena.get('/api/sessions?query=' + query).json()]
    assert sid not in listed() and sid not in listed('shade')
    waiting = arena.get(f'{url}?a={a}&b={b}')
    assert waiting.json()['waiting']['prompt'] == 'Which plant likes shade?'
    assert [set(side) for side in waiting.json()['waiting']['sides']] == [{'content'}] * 2
    assert 'fixture-model' not in waiting.text
    assert arena.get(f'{url}?a={b}&b={a}').json() == {'waiting': None}

    assert arena.post('/api/compare/votes', {'a': a, 'b': b, 'vote': 'A'}).status_code == 200
    assert sid in listed() and sid in listed('shade')
    assert arena.get(f'{url}?a={a}&b={b}').json() == {'waiting': None}
    with httpx.Client(base_url=arena.url, timeout=10, trust_env=False) as client:
        assert client.delete(f'{url}/{sid}').status_code == 409  # it has a vote
        assert client.delete(url + '/' + 'a' * 32).status_code == 409  # a chat, not a comparison
        skipped = 'blind-waiting-trial-two'
        a, b = pair_of_answers(arena, skipped, 'Another question')
        assert client.delete(f'{url}/{skipped}').status_code == 204
        assert client.get(f'/api/sessions/{skipped}').status_code == 404
        assert client.get(f'{url}?a={a}&b={b}').json() == {'waiting': None}


def test_prompt_set_and_vote_require_a_matching_pair_and_survive_restart(arena):
    root = arena.url + '/api/compare'
    preview = {'name': 'Release checks', 'prompt': 'Describe the release.'}
    with httpx.Client(timeout=10, trust_env=False) as client:
        first = client.post(root + '/sets', json=preview)
        assert first.status_code == 200, first.text
        sid = first.json()['id']
        second = client.post(root + '/sets', json=preview | {'prompt': 'Check the docs.'})
        assert second.json()['prompts'] == [preview['prompt'], 'Check the docs.']

        def run(session, side, prompt):
            _, events = chat_events(arena, prompt, session_id=session, pane_id='blind-' + side,
                                    pane=0 if side == 'a' else 1)
            return next(event['run_id'] for event in events if event['type'] == 'done')

        a = run('blind-fixture-trial-one', 'a', preview['prompt'])
        unrelated = run('blind-fixture-trial-two', 'b', preview['prompt'])
        assert client.post(root + '/votes', json={'a': a, 'b': unrelated, 'vote': 'A'}).status_code == 409
        different = run('blind-fixture-trial-one', 'b', 'A different question.')
        assert client.post(root + '/votes', json={'a': a, 'b': different, 'vote': 'A'}).status_code == 409
        b = run('blind-fixture-trial-one', 'b', preview['prompt'])
        ballot = {'a': a, 'b': b, 'vote': 'tie'}
        saved = client.post(root + '/votes', json=ballot)
        assert saved.status_code == 200, saved.text
        value = saved.json()
        assert value['vote'] == 'tie'
        assert value['sides'][0]['model'] == 'fixture-model'
        assert value['sides'][1]['metrics']['ttft_ms'] > 0
        assert client.post(root + '/votes', json=ballot).json() == value
        assert client.post(root + '/votes', json=ballot | {'vote': 'B'}).status_code == 409
        arena.restart()
        assert client.get(root + '/votes/' + value['id']).json() == value
        assert client.get(root + '/sets').json()['items'][0]['id'] == sid


@pytest.mark.e2e
@pytest.mark.critical
def test_mobile_blind_compare_saves_prompt_and_reveals_after_vote(page, arena):
    from playwright.sync_api import expect

    from conftest import compare_action

    for name, model in [('Profile 1', 'fixture-model'), ('Profile 2', 'fixture-vision')]:
        assert arena.post('/api/profiles', {'engine': 'fixture', 'model': model, 'name': name}).status_code == 201

    def open_compare():
        if 'view=smart-compare' not in page.url:  # the page has its own address, so a reload stays on it
            compare_action(page, '#quickBlind')
        dialog = page.get_by_role('region', name='Smart Compare', exact=True)
        expect(dialog.get_by_role('combobox', name='Second profile')).to_have_value(
            arena.get('/api/profiles').json()['profiles'][1]['id'])
        return dialog

    page.set_viewport_size({'width': 390, 'height': 844})
    page.context.add_init_script("localStorage.setItem('tqa.mode', 'easy'); localStorage.setItem('tqa.extras', '[\"blind\"]')")
    page.goto(arena.url)
    text = 'Write a short maintenance summary.'
    page.locator('#prompt').fill(text)
    dialog = open_compare()
    expect(dialog.get_by_role('textbox', name='Question', exact=True)).to_have_value(text)
    dialog.get_by_text('Saved questions', exact=True).click()
    dialog.get_by_role('textbox', name='Name of the set').fill('Maintenance')
    dialog.get_by_role('button', name='Save question').click()
    expect(dialog.get_by_role('status')).to_have_text('Question saved')

    dialog.get_by_role('button', name='Get two answers').click()
    expect(dialog.get_by_role('button', name='Tie', exact=True)).to_be_visible()
    expect(dialog.locator('#blindMetaA')).to_be_hidden()
    expect(dialog.locator('#blindMetaB')).to_be_hidden()
    assert not dialog.locator('#blindResults').get_by_text('fixture-vision', exact=False).count()
    expect(dialog.get_by_text('Fixture response to: ' + text, exact=True)).to_have_count(2)
    dialog.get_by_role('button', name='Tie', exact=True).click()
    expect(dialog.get_by_role('status')).to_have_text('Vote saved · Tie')
    speed = dialog.locator('#blindMetaA').get_by_text('to the first word')
    expect(speed).to_be_hidden()  # for Expert controls only, like the speed of every other answer
    page.evaluate("document.body.classList.remove('easy')")
    expect(speed).to_be_visible()
    page.evaluate("document.body.classList.add('easy')")
    expect(dialog.get_by_text('fixture-vision', exact=False)).to_be_visible()
    shown = [dialog.locator('#blindMeta' + side).inner_text().split(' \u00b7 ')[0] for side in 'AB']
    assert sorted(shown) == ['Profile 1', 'Profile 2']  # two profiles may share a model, so their names are shown

    page.reload()
    dialog = open_compare()
    dialog.get_by_text('Saved questions', exact=True).click()
    dialog.get_by_role('combobox', name='Set', exact=True).select_option(label='Maintenance')
    expect(dialog.locator("#voteSummary")).to_contain_text("0 wins, 1 tie, 0 losses")
    dialog.locator("#preferProfile").click()
    expect(dialog.locator("#clearPreference")).to_be_visible()
    dialog.locator("#clearPreference").click()
    dialog.get_by_role('combobox', name='Question in this set', exact=True).select_option('0')
    expect(dialog.get_by_role('textbox', name='Question', exact=True)).to_have_value(text)
    dialog.get_by_role('combobox', name='Open an earlier vote').select_option(label='Tie · ' + text)
    expect(dialog.get_by_role('status')).to_have_text('Vote saved · Tie')
    expect(dialog.locator('#blindMetaB')).to_be_visible()
    dialog.locator('#blindRestart').click()
    dialog.locator('#useFirstProfile').click()
    expect(dialog).to_be_hidden()
    expect(page.locator('#prompt')).to_have_value(text)
    assert page.evaluate('panes[0].history.length') == 0


@pytest.mark.e2e
def test_smart_compare_with_one_profile_says_what_is_missing(page, arena):
    from playwright.sync_api import expect
    arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Only one'})
    page.goto(arena.url + '/?view=blind')
    needs = page.locator('#blindNeeds')
    expect(needs).to_contain_text('You have one model profile. Smart Compare needs two.')
    expect(page.locator('#blindStart')).to_be_disabled()
    needs.get_by_role('button', name='New profile').click()
    form = page.get_by_role('dialog', name='New profile')
    form.get_by_label('Profile name').fill('Another')
    form.get_by_role('button', name='Save profile').click()
    expect(needs).to_be_hidden()
    expect(page.locator('#blindStart')).to_be_enabled()
    assert page.locator('#blindFirst').input_value() != page.locator('#blindSecond').input_value()


@pytest.mark.e2e
@pytest.mark.parametrize('view', ['smart-compare', 'blind'])
def test_smart_compare_opens_at_the_new_and_the_old_address(page, arena, view):
    from playwright.sync_api import expect
    page.goto(arena.url + '/?view=' + view)
    expect(page.locator('#blindCompare')).to_be_visible()
    expect(page.locator('#placeTitle')).to_have_text('Smart Compare')
    expect(page).to_have_title('Smart Compare - tqArena')
    expect(page).to_have_url(arena.url + '/?view=smart-compare')
    expect(page.get_by_text('Two answers, names hidden until you vote.', exact=True)).to_be_visible()


@pytest.mark.e2e
@pytest.mark.parametrize('width,height', [(1280, 800), (390, 844)])
def test_two_answers_wait_for_the_vote_when_the_page_is_left(page, arena, width, height):
    from playwright.sync_api import expect
    for name in ('tqllm', 'fixture-model'):  # the second profile has the name of its model
        arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': name})
    page.set_viewport_size({'width': width, 'height': height})
    page.goto(arena.url + '/?view=smart-compare')
    expect(page.locator('#blindStart')).to_be_enabled()
    text = 'A long question.\n\n' + 'One more line for a long answer.\n\n' * 60
    page.locator('#blindPrompt').fill(text)
    page.locator('#blindStart').click()

    def waiting():
        ballot = page.locator('#blindBallot')
        expect(ballot).to_be_visible()
        expect(ballot).to_be_in_viewport(ratio=1)  # also below a long answer
        expect(page.locator('#blindSetup')).to_be_hidden()
        expect(page.locator('#blindAnswerB')).to_contain_text('Fixture response to')
        expect(page.locator('#blindMetaA')).to_be_hidden()
        expect(page.locator('#blindMetaB')).to_be_hidden()
        assert page.locator('#blindResults').bounding_box()['height'] > height

    waiting()
    page.get_by_role('button', name='Back to the chat').click()
    expect(page.locator('#blindCompare')).to_be_hidden()
    assert not [chat for chat in arena.get('/api/sessions').json() if chat['id'].startswith('blind-')]
    page.evaluate("arenaShell.go('blind')")
    waiting()
    page.reload()
    waiting()
    page.get_by_role('button', name='A is better').click()
    expect(page.locator('#blindStatus')).to_have_text('Vote saved \u00b7 A is better')
    shown = [page.locator('#blindMeta' + side).inner_text() for side in 'AB']
    assert all(value.count('fixture-model') == 1 for value in shown), shown
    page.locator('#blindRestart').click()
    expect(page.locator('#blindSetup')).to_be_visible()
    expect(page.locator('#voteSummary')).to_contain_text('1 win, 0 ties, 0 losses')
    page.reload()
    expect(page.locator('#blindSetup')).to_be_visible()

    page.locator('#blindPrompt').fill('A question to skip')
    page.locator('#blindStart').click()
    page.get_by_role('button', name='Skip', exact=True).click()
    expect(page.locator('#blindSetup')).to_be_visible()
    expect(page.locator('#blindPrompt')).to_have_value('A question to skip')
    page.reload()
    expect(page.locator('#blindStart')).to_be_enabled()
    expect(page.locator('#blindBallot')).to_be_hidden()


@pytest.mark.e2e
def test_stop_leaves_no_comparison_behind(page, arena):
    from playwright.sync_api import expect
    for name in ('One', 'Two'):
        arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': name})
    page.goto(arena.url + '/?view=smart-compare')
    expect(page.locator('#blindStart')).to_be_enabled()
    page.locator('#blindPrompt').fill('SLOW question')
    sent = []  # listens before the page connects: its first message can go out before a listener added later
    page.on('websocket', lambda socket: socket.on('framesent', lambda frame: sent.append(str(frame))))
    page.locator('#blindStart').click()
    deadline = time.monotonic() + 10
    while not any('blind-' in frame for frame in sent):
        assert time.monotonic() < deadline, 'the comparison was never sent'
        page.wait_for_timeout(20)
    sid = re.search(r'blind-[a-f0-9][a-f0-9-]{30,}', next(frame for frame in sent if 'blind-' in frame)).group()
    page.wait_for_function("sid => fetch('/api/sessions/' + sid).then(answer => answer.ok)", arg=sid)
    with page.expect_response(lambda answer: answer.request.method == 'DELETE') as gone:
        page.locator('#blindStop').click()
    assert gone.value.status == 204
    expect(page.locator('#blindStatus')).to_have_text('Stopped')
    expect(page.locator('#blindSetup')).to_be_visible()
    assert arena.get('/api/sessions/' + sid).status_code == 404
