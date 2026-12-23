"""Message actions remain reachable inside the chat at each supported layout."""
import pytest
from playwright.sync_api import expect

from test_modes_e2e import fresh
from test_regressions_e2e import generate, finished

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


@pytest.mark.parametrize('width', [390, 1280])
@pytest.mark.parametrize('easy', [False, True])
@pytest.mark.parametrize('text', ['Short prompt', 'A longer prompt with context. ' * 16])
def test_message_actions_stay_inside_chat(page, width, easy, text):
    page.set_viewport_size({'width': width, 'height': 900})
    if easy:
        fresh(page)
    generate(page, text)
    finished(page)
    message = page.locator('.msg.user').first
    message.hover()
    actions = message.locator('.message-actions')
    for label in ('Copy message', 'Edit message', 'More for this message'):
        button = actions.get_by_role('button', name=label, exact=True)
        button.scroll_into_view_if_needed()
        expect(button).to_be_in_viewport()
        box = button.bounding_box()
        chat = page.locator('.pane .body').first.bounding_box()
        assert box['x'] >= chat['x']
        assert box['x'] + box['width'] <= chat['x'] + chat['width'] + 1
    actions.get_by_role('button', name='More for this message', exact=True).click()
    menu = page.get_by_role('menu', name='More for this message')
    expect(menu.get_by_role('menuitem', name='Continue in a new chat')).to_be_in_viewport(ratio=1)
    page.keyboard.press('Escape')
    actions.get_by_role('button', name='Edit message', exact=True).click()
    expect(page.locator('#prompt')).to_have_value(text.strip())
    expect(page.locator('#prompt')).to_be_focused()
