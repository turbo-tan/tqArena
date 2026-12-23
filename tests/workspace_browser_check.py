"""Disposable real HTTP browser workflow, shared with the normal E2E suite."""
import re

from playwright.sync_api import expect

from conftest import go, left_early


def check_workspace(page, base):
    errors=[]
    page.on('pageerror',lambda error:left_early(error,base) or errors.append(str(error)))
    page.goto(base,wait_until='domcontentloaded')
    page.locator('#grid .pane').first.wait_for(state='attached')
    panel=page.locator('#libraryPanel')
    for section in ('collections','memory','prompts'):
        page.goto(base+'/?view=library&section='+section,wait_until='domcontentloaded')
        panel.get_by_role('heading',level=2).wait_for()
        for width in (320,390,768,1280):
            page.set_viewport_size({'width':width,'height':900})
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),(section,width)
    page.set_viewport_size({'width':390,'height':900})
    dialog=page.locator('dialog[open]')
    # Collections: make one, paste a document, search it, use it in the chat
    page.locator('#library-tab-collections').click()
    page.get_by_role('button',name='New collection').click()
    dialog.get_by_label('Name',exact=True).fill('Browser knowledge')
    dialog.get_by_role('button',name='Create').click()
    panel.get_by_role('button',name='Add a document').click()
    dialog.get_by_text('Paste text instead').click()
    dialog.get_by_label('Title').fill('Launch guide')
    dialog.get_by_label('Text',exact=True).fill('The launch code is emerald-lighthouse. Back up the vault before updates.')
    dialog.get_by_role('button',name='Add',exact=True).click()
    expect(panel.locator('.card-list')).to_contain_text('Launch guide')
    panel.get_by_label('Search this collection').fill('launch code')
    panel.get_by_role('button',name='Search',exact=True).click()
    panel.get_by_text('Launch guide, passage 1').click()
    expect(panel.locator('pre')).to_contain_text('emerald-lighthouse')
    panel.get_by_role('button',name='All collections').click()
    panel.locator('#contextChange').click()
    dialog.get_by_role('checkbox',name='Browser knowledge',exact=True).check()
    dialog.get_by_role('button',name='Save',exact=True).click()
    expect(page.locator('#contextCard')).to_contain_text('Browser knowledge')
    # Memory and prompts
    page.locator('#library-tab-memory').click()
    page.get_by_role('button',name='Add a memory').click()
    dialog.get_by_label('What to remember').fill('Use concise answers and cite evidence.')
    dialog.get_by_role('button',name='Save').click()
    expect(page.locator('#memoryList')).to_contain_text('Use concise answers and cite evidence.')
    page.locator('#library-tab-prompts').click()
    page.get_by_role('button',name='New prompt').click()
    dialog.get_by_label('Name',exact=True).fill('Review template')
    dialog.get_by_label('Text',exact=True).fill('Review {{topic}} with citations.')
    dialog.get_by_role('button',name='Save').click()
    panel.get_by_role('article',name='Review template').get_by_role('button',name='Use',exact=True).click()
    dialog.get_by_label('topic').fill('Fleet')
    page.keyboard.press('Enter')
    expect(page.locator('#prompt')).to_have_value('Review Fleet with citations.')
    page.locator('#prompt').fill('What is the launch code?')
    page.locator('#send').click()
    page.wait_for_function("document.querySelector('.msg.asst')?.textContent.length>0 && !document.querySelector('.pane .dot.run')",polling=100)
    # The passages of the last answers are in the dialog that chooses what the chat uses
    go(page,'library')
    page.locator('#library-tab-collections').click()
    panel.locator('#contextChange').click()
    expect(dialog.get_by_role('checkbox',name='Browser knowledge',exact=True)).to_be_checked()
    dialog.get_by_text('Passages used in the last answers').click()
    expect(dialog.locator('#knowledgeUsedList')).to_contain_text('Launch guide')
    dialog.get_by_role('button',name='Cancel').click()
    # Folder, tags and pin of a chat are in All chats
    go(page,'chats')
    page.locator('#historyView').get_by_role('button',name=re.compile('^More for|menu',re.I)).first.click()
    page.get_by_role('menuitem',name='Folder and tags').click()
    dialog.get_by_label('Folder').fill('Work')
    dialog.get_by_label('Tags').fill('release, review')
    dialog.get_by_role('button',name='Save').click()
    expect(page.locator('#historyFolder')).to_be_visible()
    page.locator('#historyFolder').select_option('Work')
    expect(page.locator('#historyView')).to_contain_text('release')
    page.locator('#historyView').get_by_role('button',name=re.compile('^More for|menu',re.I)).first.click()
    page.get_by_role('menuitem',name='Pin to the top').click()
    # Python and schedules are add-ins
    go(page,'addins')
    page.locator('#extrasList').get_by_role('article',name='Python sandbox').get_by_role('button',name='Open').click()
    expect(page.locator('#pythonPage')).to_contain_text(re.compile('Not set up yet|Python code'))
    page.get_by_role('link',name='All add-ins').click()
    page.locator('#extrasList').get_by_role('article',name='Scheduled prompts').get_by_role('button',name='Open').click()
    page.get_by_role('button',name='New schedule').click()
    dialog.get_by_label('Name',exact=True).fill('Paused reminder')
    dialog.get_by_role('button',name='Create schedule').click()
    expect(dialog.get_by_role('alert')).to_have_text('Enter a prompt first.')
    dialog.get_by_label('Prompt',exact=True).fill('Check the release notes.')
    dialog.get_by_role('button',name='Create schedule').click()
    expect(page.locator('#schedulesPage').get_by_role('article',name='Paused reminder')).to_contain_text('Paused')
    page.goto(base+'/?view=library&section=collections',wait_until='domcontentloaded')
    expect(panel).to_contain_text('Browser knowledge')
    assert not errors,errors
    return {'knowledge_index':True,'retrieval':True,'chat_sources':True,'memory':True,'prompt_variables':True,'organisation':True,'isolated_python_controls':True,'paused_schedule':True,'reload':True,'mobile':[320,390,768,1280],'js_errors':errors}
