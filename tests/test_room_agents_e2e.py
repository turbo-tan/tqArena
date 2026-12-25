"""Connected agents in a Room: add one, write to it without a model, see that it hears you, read its answer."""
import httpx
import pytest
from playwright.sync_api import expect

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


def call(arena, key, verb, **args):
    r = httpx.post(arena.url + '/agent/v1/' + verb, json=args, headers={'Authorization': 'Bearer ' + key})
    assert r.status_code < 300, r.text
    return r.json()


@pytest.mark.parametrize('width', [1440, 390])
def test_talk_with_connected_agents(page, arena, width):
    keys = {n: arena.post('/api/loom/agents', {'name': n, 'runtime': 'rest', 'rooms': '*'}).json()['key'] for n in ('claude', 'helper')}
    page.set_viewport_size({'width': width, 'height': 900 if width > 800 else 844})
    page.goto(arena.url + '/?room=')
    page.wait_for_function('profiles.chatEngines().length > 0')
    page.evaluate("people.start('new')")
    start = page.locator('#roomWithAgents')
    for name in keys:
        start.get_by_label('@' + name).check()
    start.get_by_role('button', name='Talk with these agents').click()
    expect(page.locator('#roomSummary')).to_have_text('@claude, @helper')
    rid = arena.get('/api/rooms').json()['rooms'][0]['id']
    assert arena.get(f'/api/rooms/{rid}').json()['agents'] == ['claude', 'helper']
    expect(page.locator('#roomAgentsLine')).to_contain_text('@claude has never connected')
    box = page.get_by_label('Room message', exact=True)
    box.fill('@cl')
    expect(page.locator('#roomSuggest')).to_contain_text('@claude')
    box.fill('Good evening both')
    page.get_by_role('button', name='Send to room', exact=True).click()
    expect(page.locator('#roomThread')).to_contain_text('Good evening both')
    assert call(arena, keys['claude'], 'get_inbox')['events'][-1]['type'] == 'room'
    expect(page.locator('#roomAgentsLine')).to_contain_text('@claude is answering', timeout=8000)
    call(arena, keys['claude'], 'send_message', room=rid, body='Good evening. **Ready.**')
    expect(page.locator('#roomThread')).to_contain_text('Good evening. Ready.', timeout=8000)



def test_add_and_remove_an_agent_in_an_open_room(page, arena):
    arena.post('/api/loom/agents', {'name': 'helper', 'runtime': 'rest', 'rooms': '*'})
    rid = arena.post('/api/rooms', {}).json()['id']
    page.goto(arena.url + '/?room=' + rid)
    page.locator('#roomStartAction').click()
    page.locator('#personDialog').get_by_role('button', name='Add @helper').click()
    expect(page.locator('#roomAgentsLine')).to_contain_text('@helper')
    page.locator('#roomSetupToggle').click()
    page.get_by_role('button', name='Remove @helper').click()
    expect(page.locator('#roomPeople [data-room-join=helper]')).to_have_count(1)
    assert arena.get(f'/api/rooms/{rid}').json()['agents'] == []


def empty_room(page, arena):
    arena.post('/api/loom/agents', {'name': 'helper', 'runtime': 'rest', 'rooms': '*'})
    page.goto(arena.url + '/?room=' + arena.post('/api/rooms', {}).json()['id'])
    expect(page.locator('#roomStartAction')).to_have_text('Add person')


def test_a_press_counts_while_the_room_is_drawn_again(page, arena):
    """An answer from the server between the press and the release must not take the button away (seen in WebKit)."""
    empty_room(page, arena)
    page.locator('#roomStartAction').hover()
    page.mouse.down()
    page.evaluate("document.dispatchEvent(new Event('tqa-engine-status'))")
    page.mouse.up()
    expect(page.locator('#personDialog')).to_be_visible()


def test_a_room_without_a_model_offers_the_connected_agents_first(page, arena):
    page.route('**/api/engines/status*', lambda route: route.fulfill(json={'engines': {'fixture': {'ok': False, 'error': 'down'}}}))
    empty_room(page, arena)
    start = page.locator('#roomStart')
    page.wait_for_function('engineStatus.fixture?.ok === false')
    expect(start.locator('button:visible')).to_have_text(['Add person', 'Connect a model'])
    page.locator('#roomStartAction').click()
    page.locator('#personDialog').get_by_role('button', name='Add @helper').click()
    expect(page.locator('#roomAgentsLine')).to_contain_text('@helper')
    expect(start).to_be_hidden()


@pytest.mark.parametrize('way', ['person', 'new'])
def test_agents_that_do_not_load_say_so_and_can_be_tried_again(page, arena, way):
    empty_room(page, arena)
    page.route('**/api/loom/presence', lambda route: route.fulfill(status=503, json={'detail': 'busy'}))
    page.evaluate("way => way === 'new' ? people.start('new') : people.person()", way)
    dialog = page.get_by_role('dialog')
    expect(dialog.get_by_role('status')).to_contain_text('The connected agents could not be loaded.')
    page.unroute('**/api/loom/presence')
    dialog.get_by_role('button', name='Try again').click()
    expect(dialog.get_by_text('@helper')).to_be_visible()
    expect(dialog.get_by_role('button', name='Try again')).to_have_count(0)
