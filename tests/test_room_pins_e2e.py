import httpx
import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


def test_pin_a_room_to_the_top(page, arena):
    owner = httpx.Client(base_url=arena.url, trust_env=False, timeout=10)
    for name in ('Team', 'Newer room'):
        room = owner.post('/api/rooms', json={'settings': {}}).json()['id']
        owner.patch(f'/api/rooms/{room}', json={'summary': name})
    page.goto(arena.url + '/?view=room')
    rows = page.locator('#sidebarChats .side-row')
    expect(rows.first).to_contain_text('Newer room')
    for item, first in (('Pin to top', 'Team'), ('Unpin', 'Newer room')):
        page.get_by_role('button', name='Menu for Team').click()
        page.get_by_role('menuitem', name=item).click()
        expect(rows.first).to_contain_text(first)
    # The icon has a size, so it can be seen
    page.get_by_role('button', name='Menu for Team').click()
    page.get_by_role('menuitem', name='Pin to top').click()
    expect(page.locator('.side-pin')).to_be_visible()
    assert page.locator('.side-pin').bounding_box()['width'] >= 12
