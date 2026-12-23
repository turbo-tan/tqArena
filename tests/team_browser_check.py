"""Account creation, same-browser isolation and member chat over real transports."""
import json
import base64
import hashlib
import hmac
import struct
import time

from playwright.sync_api import expect

from conftest import go, left_early

PASSWORD='browser-account-password-long'


def check_team(page,base):
    errors=[];page.on('pageerror',lambda e:left_early(e,base) or errors.append(str(e)))
    page.goto(base,wait_until='domcontentloaded');page.locator('#grid .pane').first.wait_for(state='attached')
    response=page.request.post(base+'/api/auth/setup',data={'username':'owner','password':PASSWORD})
    assert response.status==200,response.text()
    page.reload(wait_until='domcontentloaded')
    page.wait_for_function("window.arenaAccount?.authenticated===true",polling=100)
    page.locator('#grid .pane').first.wait_for(state='attached')
    go(page,'settings','privacy')
    page.get_by_role('button',name='New account').click()
    dialog=page.get_by_role('dialog',name='New account')
    dialog.get_by_label('Name',exact=True).fill('alicebrowser')
    dialog.get_by_label('First password').fill(PASSWORD)
    dialog.get_by_text('Limits and tools').click()
    dialog.get_by_label('Longest answer in tokens').fill('64')
    dialog.locator('#accountEngines input').first.check()  # the fixture engine's display name may change
    dialog.get_by_role('button',name='Create account').click()
    expect(page.locator('#accountsPanel')).to_contain_text('alicebrowser')
    go(page,'chat')
    page.locator('#prompt').fill('OWNER PRIVATE MESSAGE')
    page.locator('#send').click(force=True)
    page.wait_for_function("document.querySelector('.msg.asst')?.textContent.length>0 && !document.querySelector('.pane .dot.run')",polling=100)
    owner_id=page.request.get(base+'/api/sessions').json()[0]['id']
    page.locator('#prompt').fill('OWNER PRIVATE UNSENT DRAFT')
    go(page,'settings','privacy');page.locator('#accountSignOut').click()
    signin=page.get_by_role('dialog',name='Sign in to tqArena',exact=True)
    signin.get_by_label('Username',exact=True).fill('alicebrowser')
    signin.get_by_label('Password',exact=True).fill(PASSWORD)
    signin.get_by_role('button',name='Sign in',exact=True).click(force=True)
    page.wait_for_function("window.arenaAccount?.username==='alicebrowser'",polling=100)
    page.locator('#grid .pane').first.wait_for(state='attached')
    assert page.locator('#prompt').input_value()!='OWNER PRIVATE UNSENT DRAFT'
    assert 'OWNER PRIVATE' not in page.locator('body').inner_text()
    assert 'OWNER PRIVATE' not in page.evaluate('JSON.stringify(localStorage)')
    # A member has no connections, add-ins, tasks or notebooks: neither in the sidebar nor by address.
    for hidden in ('#bTools','#loomMode','#sidebarNotebooks'):
        assert page.locator(hidden).is_hidden(),hidden
    go(page,'settings')
    assert page.locator('#settingsTabs [role=tab]:visible').all_inner_texts()==['Appearance','Chat','Privacy and accounts']
    assert page.locator('#engAdd').is_hidden()
    go(page,'chat')
    assert page.request.get(base+'/api/sessions/'+owner_id).status==404
    page.locator('#prompt').fill('ALICE PRIVATE CHAT')
    page.locator('#send').click(force=True)
    page.wait_for_function("document.querySelector('.msg.asst')?.textContent.length>0 && !document.querySelector('.pane .dot.run')",polling=100)
    assert len(page.request.get(base+'/api/sessions').json())==1
    go(page,'library')
    assert page.locator('#libraryTabs [role=tab]:visible').all_inner_texts()==['Collections','Memory','Prompts']
    go(page,'settings','privacy')
    assert page.locator('#accountsPanel').inner_text()==''
    twostep=page.locator('#twoStep')
    twostep.get_by_text('Set it up',exact=True).click()
    twostep.get_by_label('Your password').fill(PASSWORD)
    twostep.get_by_role('button',name='Set up two-step sign-in').click()
    secret_field=twostep.get_by_label('Key for your app')
    secret_field.wait_for()
    secret=secret_field.input_value()
    digest=hmac.new(base64.b32decode(secret),struct.pack('>Q',int(time.time()//30)),hashlib.sha1).digest()
    offset=digest[-1]&15
    code=f'{(int.from_bytes(digest[offset:offset+4],"big")&0x7fffffff)%1000000:06d}'
    twostep.get_by_label('Six-digit code from the app').fill(code)
    twostep.get_by_role('button',name='Switch on').click()
    codes=twostep.locator('#recoveryCodes').inner_text().splitlines()
    assert len(codes)==10
    with page.expect_download() as downloaded:
        twostep.get_by_role('button',name='Download the codes').click()
    assert downloaded.value.suggested_filename=='tqarena-recovery-codes.txt'
    twostep.get_by_role('button',name='I saved them').click()
    expect(twostep.locator('.status')).to_have_text('On')
    assert secret not in twostep.inner_html() and codes[0] not in twostep.inner_html()
    go(page,'settings','privacy');page.locator('#accountSignOut').click()
    signin=page.get_by_role('dialog',name='Sign in to tqArena',exact=True)
    signin.get_by_label('Username',exact=True).fill('alicebrowser')
    signin.get_by_label('Password',exact=True).fill(PASSWORD)
    signin.get_by_label('Code from your app (only with two-step sign-in)',exact=True).fill(codes[0])
    signin.get_by_role('button',name='Sign in',exact=True).click(force=True)
    page.wait_for_function("window.arenaAccount?.username==='alicebrowser'",polling=100)
    go(page,'settings','privacy')
    card=page.locator('#passwordCard')
    card.get_by_text('Change it',exact=True).click()
    card.get_by_label('Old password').fill(PASSWORD)
    card.get_by_label('New password').fill('new-browser-member-password')
    card.get_by_label('Code from your app').fill(codes[1])
    with page.expect_navigation():
        card.get_by_role('button',name='Change password').click()
    page.wait_for_function("window.arenaAccount?.username==='alicebrowser'",polling=100)
    assert not errors,errors
    return {'owner_account_creation':True,'same_browser_draft_isolation':True,'foreign_history_denied':True,'member_generation':True,'owner_controls_hidden':True,'mfa_enrollment_recovery':True,'password_change':True,'js_errors':errors}
