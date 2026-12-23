"""History/file round trip over real UI, HTTP and streamed fixture responses."""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / 'demo/06-history-attachments/files'


def click_visible(page, locator):
    locator.evaluate("e=>e.scrollIntoView({block:'nearest',inline:'center',behavior:'instant'})")
    page.wait_for_function("e=>{const r=e.getBoundingClientRect();return !e.disabled&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}",arg=locator.element_handle(),polling=100)
    box=locator.bounding_box()
    page.mouse.click(box['x']+box['width']/2,box['y']+box['height']/2)


def open_history(page):
    """All chats, through the sidebar; on a phone the sidebar opens first."""
    if page.locator('#historyView').is_visible():
        return
    if not page.locator('#bHistory').is_visible():
        click_visible(page,page.locator('#sidebarToggle'))
    click_visible(page,page.locator('#bHistory'))
    page.wait_for_function("()=>{const r=document.querySelector('#historyView').getBoundingClientRect();return r.width>0&&r.right<=innerWidth+1&&r.left>=0}",polling=100)


def row_action(page, name, chat=None):
    row=page.locator('#sessBody .chat-row' + (chat or '')).first
    click_visible(page,row.get_by_role('button',name=re.compile('^Menu for ')))
    click_visible(page,page.get_by_role('menuitem',name=name,exact=True))


def check_history_attachments(page, base, downloads):
    errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    # Seed the documented completed chat through actual HTTP, then restore it in UI.
    if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
    from demo.sandbox import api,seed_history
    engine=api(base,'/api/config')['engines'][0]['id']
    seed_history(base,engine)
    page.goto(base,wait_until='domcontentloaded')
    page.add_style_tag(content='*,*::before,*::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}')
    page.locator('#grid .pane').first.wait_for(state='attached')
    page.locator('#fileInput').set_input_files([FILES/'event-brief.md',FILES/'budget.csv'])
    page.wait_for_function("document.querySelector('#attachments').textContent.includes('event-brief.md') && document.querySelector('#attachments').textContent.includes('budget.csv')",polling=100)
    for name in ('event-brief.md','budget.csv'):
        click_visible(page,page.get_by_role('button',name='Remove '+name,exact=True))
    open_history(page)
    page.wait_for_function("document.querySelectorAll('#sessBody .chat-row').length===1",polling=100)
    click_visible(page,page.locator('#sessBody .session-open').first)
    page.wait_for_function("document.querySelectorAll('.msg.user a.attachment-download').length===2",polling=100)
    def check_downloads():
        links=page.locator('.msg.user a.attachment-download')
        assert links.count()==2
        for name in ('event-brief.md','budget.csv'):
            with page.expect_download() as event:
                click_visible(page,page.get_by_role('link',name='Download attachment: '+name,exact=True))
            dest=downloads/name
            event.value.save_as(dest)
            assert dest.read_bytes()==(FILES/name).read_bytes()
    check_downloads()
    open_history(page)
    page.wait_for_function("document.querySelectorAll('#sessBody .chat-row').length===1",polling=100)
    row_action(page,'Rename')
    page.get_by_role('dialog',name='Rename chat').get_by_label('Name').fill('Cedar planning')
    page.keyboard.press('Enter')
    page.wait_for_function("document.querySelector('#sessBody').textContent.includes('Cedar planning')",polling=100)
    with page.expect_download() as event:
        row_action(page,'Export')
    exported=downloads/'cedar-chat.json'
    event.value.save_as(exported)
    payload=json.loads(exported.read_text())
    original=payload['session']['id']
    assert len(payload['attachments'])==2
    screenshot=os.environ.get('ARENA_DEMO_SCREENSHOTS')
    if screenshot:
        import base64
        out=Path(screenshot);out.mkdir(parents=True,exist_ok=True)
        cdp=page.context.new_cdp_session(page)
        out.joinpath('history.png').write_bytes(base64.b64decode(cdp.send('Page.captureScreenshot',{'format':'png','fromSurface':True})['data']))
    if not page.locator('#sidebarNew').is_visible():
        click_visible(page,page.locator('#sidebarToggle'))
    click_visible(page,page.locator('#sidebarNew'))
    page.wait_for_function("document.querySelectorAll('.msg.user').length===0",polling=100)
    assert page.locator('.msg.user').count()==0
    open_history(page)
    with page.expect_response(lambda response: '/api/sessions?query=Cedar%20planning' in response.url) as search:
        page.locator('#historySearch').fill('Cedar planning')
    assert search.value.ok
    page.wait_for_function("document.querySelectorAll('#sessBody .chat-row').length===1",polling=100)
    click_visible(page,page.locator('#sessBody .session-open').first)
    page.wait_for_function("document.querySelectorAll('.msg.user a.attachment-download').length===2",polling=100)
    page.reload(wait_until='domcontentloaded')
    page.add_style_tag(content='*,*::before,*::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}')
    page.wait_for_function("document.querySelectorAll('.msg.user a.attachment-download').length===2",polling=100)
    check_downloads()
    if screenshot:
        cdp=page.context.new_cdp_session(page)
        out.joinpath('restored-attachments.png').write_bytes(base64.b64decode(cdp.send('Page.captureScreenshot',{'format':'png','fromSurface':True})['data']))
    original_href=page.locator('.msg.user a.attachment-download').first.get_attribute('href')
    open_history(page)
    page.locator('#sessionImportFile').set_input_files(exported)
    page.wait_for_function("async()=>{const r=await fetch('/api/sessions');return (await r.json()).length===2}",polling=100)
    page.wait_for_function("document.querySelectorAll('.msg.user a.attachment-download').length===2 && document.querySelector('#chatTitle').textContent.includes('Cedar planning')",polling=100)
    page.wait_for_function("old=>{const a=document.querySelector('.msg.user a.attachment-download');return a && a.getAttribute('href')!==old}",arg=original_href,polling=100)
    check_downloads()
    open_history(page)
    page.wait_for_function("document.querySelectorAll('#sessBody .chat-row').length===2",polling=100)
    row_action(page,'Delete chat','[aria-current=true]')
    click_visible(page,page.get_by_role('alertdialog').get_by_role('button',name='Delete chat'))
    page.wait_for_function("document.querySelectorAll('#sessBody .chat-row').length===1",polling=100)
    sessions=page.request.get(base+'/api/sessions').json()
    assert sessions[0]['id']==original
    assert not errors,errors
    return {'upload':True,'restore_after_new_session':True,'reload':True,'download_bytes_match':True,
            'export_import':True,'delete_import_preserves_original':True,'js_errors':errors}
