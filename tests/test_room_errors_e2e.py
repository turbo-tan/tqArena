"""A room member that cannot answer says so in words, with Try again, Choose another model, Pause and Details."""
import re

import pytest
from playwright.sync_api import expect

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


def failing_room(arena):
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Writer'}).json()
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    arena.post(f'/api/rooms/{rid}/participants', {'slug': 'writer', 'profile_id': profile['id']})
    return rid


@pytest.mark.parametrize('width', [1440, 390])
def test_room_member_error_actions(page, arena, engine, width):
    rid = failing_room(arena)
    page.set_viewport_size({'width': width, 'height': 900 if width > 800 else 844})
    page.goto(arena.url + '/?room=' + rid)
    page.get_by_label('Room message', exact=True).fill('@writer HTTP_ERROR')
    page.get_by_role('button', name='Send to room', exact=True).click()
    block = page.locator('#roomThread .room-error')
    expect(block).to_contain_text('@writer could not answer. Controlled HTTP fixture (not a model) had an error of its own.')
    expect(block.locator('summary', has_text='Details')).to_be_visible()
    expect(block.locator('code')).to_contain_text('fixture engine rejected request')
    for name in ('Try again', 'Choose another model', 'Pause @writer'):
        expect(block.get_by_role('button', name=name)).to_be_visible()
    if width > 800:
        expect(page.locator('#roomMembers .failing')).to_have_count(1)
    calls = len(engine.requests)
    block.get_by_role('button', name='Try again').click()
    expect(page.locator('#roomThread')).to_contain_text('@writer please answer again.')
    expect(page.locator('#roomThread .room-error')).to_have_count(2, timeout=10000)
    assert len(engine.requests) > calls


def test_room_member_error_mute(page, arena):
    rid = failing_room(arena)
    page.goto(arena.url + '/?room=' + rid)
    page.get_by_label('Room message', exact=True).fill('@writer HTTP_ERROR')
    page.get_by_role('button', name='Send to room', exact=True).click()
    page.locator('#roomThread .room-error').get_by_role('button', name='Pause @writer').click()
    expect(page.locator('#roomMembers')).to_contain_text('(paused)')
    assert arena.get('/api/rooms/' + rid).json()['participants'][0]['muted'] is True


@pytest.mark.parametrize('width', [1440, 390])
def test_room_composer_single_primary(page, arena, width):
    from test_agora import configured_room
    rid = configured_room(arena, models=('alpha',), config={'reply_limit': 0})
    page.set_viewport_size({'width': width, 'height': 900 if width > 800 else 844})
    page.goto(arena.url + '/?room=' + rid)
    composer = page.locator('#roomComposer')
    page.get_by_label('Room message', exact=True).fill('@alpha hello')
    expect(composer.locator('button.pri:visible')).to_have_count(1)
    expect(page.locator('#roomSend')).to_be_visible()
    expect(page.locator('#roomStop')).to_be_hidden()
    # phones hide the room bar (title and settings live in the header and More menu); Summarise stays in the + menu
    if width > 800:
        expect(page.locator('#roomSynthTop')).to_be_visible()
    else:
        expect(page.locator('#roomSynthTop')).to_be_hidden()
    expect(page.get_by_role('button', name='Add to the room', exact=True)).to_be_visible()
    page.locator('#roomPlus').click()
    for name in ('Attach files', 'Attach a link', 'Summarise'):
        expect(page.get_by_role('menuitem', name=name)).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.locator('#roomPlusMenu')).to_be_hidden()
    send_box = page.locator('#roomSend').bounding_box()
    page.evaluate("""() => { const o = new MutationObserver(() => {
        const stop = document.querySelector('#roomStop');
        if (!stop.hidden && !window.__stopBox) window.__stopBox = {send: document.querySelector('#roomSend').hidden, box: stop.getBoundingClientRect().toJSON()};
    }); o.observe(document.querySelector('#roomStop'), {attributes: true}); }""")
    page.get_by_label('Room message', exact=True).fill('@alpha SLOW hello')
    page.locator('#roomSend').click()
    expect(page.locator('#roomThread')).to_contain_text('NEW_POINT_alpha')
    seen = page.evaluate('window.__stopBox')
    if seen:
        assert seen['send'] is True
        assert abs(seen['box']['x'] + seen['box']['width'] - send_box['x'] - send_box['width']) < 8


@pytest.mark.parametrize('width', [1440, 390])
def test_room_mention_autocomplete(page, arena, width):
    from test_agora import configured_room
    rid = configured_room(arena, models=('alpha', 'beta'), config={'reply_limit': 0})
    page.set_viewport_size({'width': width, 'height': 900 if width > 800 else 844})
    page.goto(arena.url + '/?room=' + rid)
    expect(page.locator('#roomMembers')).to_contain_text('@alpha')
    prompt = page.get_by_label('Room message', exact=True)
    prompt.click()
    prompt.type('Hi @a')
    box = page.get_by_role('listbox', name='Suggestions')
    expect(box).to_be_visible()
    expect(box.get_by_role('option')).to_have_count(1)
    expect(box.get_by_role('option').first).to_contain_text('@alpha')
    prompt.press('Enter')
    expect(prompt).to_have_value('Hi @alpha ')
    expect(box).to_be_hidden()
    assert arena.get(f'/api/rooms/{rid}').json()['messages'] == []
    prompt.fill('')
    prompt.type('/')
    expect(box.get_by_role('option')).to_have_count(3)
    expect(box).to_contain_text('/synthesize')
    prompt.type('sy')
    prompt.press('Tab')
    expect(prompt).to_have_value('/synthesize')
    prompt.fill('')
    prompt.type('/rul')
    prompt.press('Enter')
    expect(prompt).to_have_value('/rules')
    page.locator('#roomSend').click()
    expect(page.locator('#roomSetup')).to_be_visible()
    expect(page.locator('[data-room-tab="rules"]')).to_have_attribute('aria-selected', 'true')
