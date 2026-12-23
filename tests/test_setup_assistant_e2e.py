"""Setup uses real HTTP/WebSocket tools; the model is an explicit test fixture."""
import httpx
import pytest
from playwright.sync_api import expect

from conftest import go

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


def open_helper(page):
    """The Setup helper card on the Add-ins page."""
    go(page, 'addins')
    page.locator('#extrasList').get_by_role('article', name='Setup helper').get_by_role('button', name='Open').click()


def test_setup_review_apply_and_reload(page, arena):
    cfg=arena.get('/api/config').json()
    cfg['engines'].append({'id':'setup-fixture','name':'Setup fixture','base_url':'mock','model':'script:setup'})
    assert httpx.put(arena.url+'/api/config',json=cfg).status_code==200
    page.reload()
    open_helper(page)
    expect(page.locator('#aiSetup')).to_be_visible()
    page.locator('#setupModel').select_option('m:setup-fixture|script:setup')
    page.locator('#setupPrompt').fill('Register a disabled example plugin')
    page.locator('#setupSend').click()
    expect(page.locator('#setupApply')).to_be_enabled(timeout=20000)
    expect(page.locator('#setupThread')).to_contain_text('not installed')
    assert not arena.get('/api/config').json()['mcp_servers']
    expect(page.locator('#setupReview .facts')).to_contain_text('example.py')  # the whole command, also of a program that does not start yet
    expect(page.locator('#setupCommandConsent')).to_be_hidden()
    page.locator('#setupApply').click()
    expect(page.locator('#setupStatus')).to_have_text('Settings saved')
    assert arena.get('/api/config').json()['mcp_servers'][0]['enabled'] is False
    page.locator('#setupClose').click()
    page.reload()
    open_helper(page)
    expect(page.locator('#setupReview')).to_contain_text('Applied')
    expect(page.locator('#setupThread')).to_contain_text('not installed')
    page.keyboard.press('Escape')
    expect(page.locator('#aiSetup')).to_be_hidden()


def test_setup_dialog_has_no_mobile_overflow_or_initial_model_call(page):
    calls=[]
    page.on('websocket',lambda ws:calls.append(ws.url) if ws.url.endswith('/api/chat/ws') else None)
    open_helper(page)
    expect(page.locator('#aiSetup')).to_be_visible()
    for width in (320,390,768,1280):
        page.set_viewport_size({'width':width,'height':900})
        boxes=page.locator('#aiSetup,#setupPrompt,#setupReview').evaluate_all('els=>els.map(e=>e.getBoundingClientRect().toJSON())')
        assert all(b['x']>=0 and b['right']<=width for b in boxes)
    assert not calls
