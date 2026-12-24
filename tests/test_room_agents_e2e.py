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
    expect(page.locator('#roomAgentsLine')).to_contain_text('@claude is not connected now')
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
