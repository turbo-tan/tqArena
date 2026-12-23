"""The simple view shows the essentials; everything else is switched on under Add-ins, Features."""
import pytest
from playwright.sync_api import expect

from conftest import go

pytestmark = [pytest.mark.e2e]


def simple(page):
    """The page fixture starts with Expert controls, which keeps every feature on: go back to what a new browser shows."""
    page.evaluate("sessionStorage.setItem('tqa.test.fresh', '1'); localStorage.removeItem('tqa.mode'); localStorage.removeItem('tqa.extras')")
    page.reload()
    page.locator('.pane').first.wait_for()


def places(page):
    return [name.strip() for name in page.locator('#chatSidebar [data-place]:visible').all_inner_texts()]


def test_simple_view_is_short_and_extras_switch_on(page, arena):
    simple(page)
    assert places(page) == ['Chat', 'Rooms', 'Notebooks', 'Library', 'All chats', 'Add-ins', 'Settings']
    go(page, 'library')
    assert page.locator('#libraryTabs [role=tab]:visible').all_inner_texts() == ['Documents', 'Collections', 'Memory', 'Prompts']

    go(page, 'addins')
    schedules = page.locator('#extrasList').get_by_role('article', name='Scheduled prompts')
    expect(schedules.get_by_role('button', name='Open')).to_have_count(0)
    page.get_by_role('switch', name='Tasks and agents').check()
    page.get_by_role('switch', name='Scheduled prompts').check()
    assert 'Tasks' in places(page)
    page.reload()  # the choice is remembered
    expect(page.locator('#loomMode')).to_be_visible()
    schedules.get_by_role('button', name='Open').click()
    expect(page.locator('#placeTitle')).to_have_text('Scheduled prompts')
    expect(page.get_by_role('button', name='New schedule')).to_be_visible()
    page.get_by_role('link', name='All add-ins').click()
    page.get_by_role('switch', name='Tasks and agents').uncheck()
    assert 'Tasks' not in places(page)


def test_a_feature_in_use_stays_visible(page, arena):
    engine = arena.get('/api/config').json()['engines'][0]['id']
    made = arena.post('/api/schedules', {'name': 'Hourly', 'engine_id': engine, 'model': 'fixture-model', 'prompt': 'hello',
                                         'interval_minutes': 60, 'max_tokens': 64, 'enabled': False})
    assert made.status_code in (200, 201), made.text
    simple(page)
    go(page, 'addins')
    card = page.locator('#extrasList').get_by_role('article', name='Scheduled prompts')
    expect(card.get_by_role('switch')).to_be_disabled()
    expect(card.get_by_role('switch')).to_be_checked()
    card.get_by_role('button', name='Open').click()
    expect(page.locator('#schedulesPage').get_by_role('article', name='Hourly')).to_contain_text('Paused')


def test_a_browser_that_used_the_old_advanced_view_keeps_every_feature(page, arena):
    go(page, 'addins')
    switches = page.locator('#extrasList [role=switch]')
    expect(switches).to_have_count(10)
    for switch in switches.all():
        expect(switch).to_be_checked()


def test_draw_waits_for_a_picture_server(page, arena, engine):
    page.reload()
    page.locator('#toolMenuToggle').click()
    draw = page.locator('#toolMenu [data-tool="generate_image"]')
    expect(draw).to_have_count(0)
    setup = page.locator('#toolMenu').locator('.tool-setup')
    expect(setup).to_contain_text('Pictures')
    expect(setup).to_contain_text('Needs a picture server')
    setup.click()  # opens the place where it is set up; nothing is switched on
    dialog = page.get_by_role('dialog', name='Set up pictures')
    assert page.evaluate('cfg.ui.tools.includes("generate_image")') is False
    engine.image_models = True
    dialog.get_by_label('Server address').fill(engine.url)
    page.locator('#imgTest').click()
    expect(page.locator('#imgStat')).to_have_text('Ready to draw')
    page.locator('#imgSave').click()
    expect(dialog).to_have_count(0)
    go(page, 'addins')
    expect(page.locator('#pictureStatus')).to_have_text('Ready')
    go(page, 'chat')
    page.locator('#toolMenuToggle').click()
    expect(setup).to_have_count(0)
    draw.click()
    expect(page.locator('#toolChips')).to_contain_text('Pictures')
