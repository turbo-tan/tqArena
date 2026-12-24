from conftest import compare_action, go, menu_action
import re
import json

import pytest
import httpx
from playwright.sync_api import expect

from test_regressions_e2e import generate, finished

pytestmark = pytest.mark.e2e


@pytest.mark.critical
@pytest.mark.parametrize('prompt', ['SVG square', 'FENCED SVG square', 'HTML page', 'FENCED HTML MODULE page'])
def test_artifact_preview_render_scripts_modules_and_sandbox(page, prompt):
    generate(page, prompt); finished(page)
    page.locator('.cbar button.html').first.click()
    frame = page.frame_locator('#mFrame')
    if 'SVG' in prompt:
        expect(frame.locator('#square')).to_have_attribute('fill', 'blue')
    elif 'MODULE' in prompt:
        # The preview has no internet: it names what the page asks for and loads it only when the user says so.
        expect(page.locator('#previewError')).to_contain_text('scene-module.js')
        expect(frame.locator('#artifact-title')).to_have_text('Fixture garden')
        page.locator('#previewAllow').click()
        expect(frame.locator('#artifact-title')).to_have_text('External module loaded')
    else:
        expect(frame.locator('#artifact-title')).to_have_text('Fixture garden')
        frame.locator('#grow').click()
        expect(frame.locator('#artifact-title')).to_have_text('Grown')
    sandbox = page.locator('#mFrame').get_attribute('sandbox')
    assert 'allow-scripts' in sandbox and 'allow-same-origin' not in sandbox
    assert page.evaluate('''() => {try {document.querySelector('#mFrame').contentWindow.document;return false}catch{return true}}''')


def test_artifact_source_revision_download_and_persistent_edit(page, tmp_path):
    generate(page, 'SVG square'); finished(page)
    page.locator('.cbar button.html').first.click()
    page.locator('#mSrc').click()
    source = page.locator('#mCode').input_value().replace('fill="blue"', 'fill="orange"')
    page.locator('#mCode').fill(source)
    page.locator('#mRun').click()
    expect(page.frame_locator('#mFrame').locator('#square')).to_have_attribute('fill', 'orange')
    assert page.locator('#mRevision option').count() >= 2
    page.locator('#mMore').click()
    with page.expect_download() as event:
        page.locator('#mDl').click()
    download = event.value; path = tmp_path / download.suggested_filename; download.save_as(path)
    assert 'fill="orange"' in path.read_text()
    page.locator('#mEdit').click()
    generate(page, 'SVG make square red'); finished(page)
    expect(page.locator('#mFinish')).to_be_visible()
    expect(page.frame_locator('#mFrame').locator('#square')).to_have_attribute('fill', 'red')
    page.locator('#mFinish').click()
    expect(page.locator('#mFinish')).to_be_hidden()


def test_preview_error_is_visible_and_does_not_break_chat(page, browser):
    generate(page, 'HTML BROKEN page'); finished(page)
    page.locator('.cbar button.html').first.click()
    message = 'Controlled artifact failure'
    if browser.browser_type.name == 'webkit':
        # WebKit can redact script messages in the opaque sandbox.
        message = re.compile(r'Controlled artifact failure|Script error\.')
    expect(page.locator('#previewError')).to_contain_text(message)
    page.locator('#mClose').click()
    generate(page, 'Still working'); finished(page)
    expect(page.locator('.msg.asst').last).to_contain_text('Still working')


def test_source_revision_survives_reload_export_and_next_edit(page, arena, engine):
    generate(page, 'SVG square'); finished(page)
    page.locator('.cbar button.html').first.click(); page.locator('#mSrc').click()
    page.locator('#mCode').fill(page.locator('#mCode').input_value().replace('fill="blue"', 'fill="orange"'))
    page.locator('#mRun').click()
    expect(page.frame_locator('#mFrame').locator('#square')).to_have_attribute('fill', 'orange')
    page.reload()
    page.locator('.cbar button.html').first.click()
    assert page.locator('#mRevision option').count() >= 2
    page.locator('#mRevision').select_option(index=page.locator('#mRevision option').count()-1)
    expect(page.frame_locator('#mFrame').locator('#square')).to_have_attribute('fill', 'orange')
    sessions = arena.get('/api/sessions').json()
    exported = arena.get('/api/sessions/' + sessions[0]['id'] + '/export').json()
    assert any('fill="orange"' in r['src'] for r in exported['session']['panes'][0]['artifacts'])
    page.locator('#mEdit').click()
    generate(page, 'SVG make square red'); finished(page)
    assert 'fill=\\"orange\\"' in json.dumps(engine.requests[-1]['body']['messages'])


@pytest.mark.parametrize('width', [360, 390, 430])
def test_mobile_layout_compact_metrics_composer_menus_and_tabs(page, width):
    page.set_viewport_size({'width': width, 'height': 844})
    expect(page.locator('#prompt')).to_be_in_viewport()
    expect(page.locator('#send')).to_be_in_viewport()
    empty = page.locator('#prompt').bounding_box()['height']
    assert page.locator('#mainComposer').bounding_box()['height'] <= 130
    expect(page.locator('#paneTabs')).to_be_hidden()
    page.locator('#prompt').fill('Draft stays visible\nwith a second\nand a third line')
    assert page.locator('#prompt').bounding_box()['height'] > empty
    page.locator('#prompt').fill('Draft stays visible')
    expect(page.locator('#send')).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.locator('#moreMenuToggle').click()
    expect(page.locator('#moreMenu')).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.locator('#moreMenu')).to_be_hidden()
    expect(page.locator('#moreMenuToggle')).to_be_focused()
    menu_action(page, '#moreCompare')
    expect(page.locator('#compareMenu')).to_be_visible()
    expect(page.locator('#nseg button')).to_have_count(4)
    page.locator('#addPane').click()
    expect(page.locator('#paneTabs [role=tab]')).to_have_count(2)
    assert page.locator('.pane:visible').count() == 1
    page.reload()
    expect(page.locator('#prompt')).to_have_value('Draft stays visible')


@pytest.mark.parametrize('width', [360, 390, 430])
def test_mobile_composer_collapses_after_send(page, width):
    page.set_viewport_size({'width': width, 'height': 844})
    empty = page.locator('#mainComposer').bounding_box()['height']
    page.locator('#prompt').fill('Send and collapse\nthree\nlines')
    assert page.locator('#mainComposer').bounding_box()['height'] > empty
    page.locator('#send').click()
    finished(page)
    expect(page.locator('#prompt')).to_have_value('')
    assert page.locator('#mainComposer').bounding_box()['height'] <= empty  # one line once the chat has begun


@pytest.mark.critical
@pytest.mark.parametrize('width', [360, 390, 430])
def test_mobile_follows_the_system_theme_compact_header_and_large_indicators(page, width):
    page.set_viewport_size({'width': width, 'height': 844})
    page.emulate_media(color_scheme='light')
    page.evaluate("localStorage.removeItem('tqa.ui.v2')")
    page.reload()
    expect(page.locator('html')).to_have_attribute('data-theme', 'light')
    page.emulate_media(color_scheme='dark')  # no reload needed
    expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
    expect(page.locator('.pane').first).to_be_visible()
    assert page.evaluate("getComputedStyle(document.body).backgroundColor.match(/[0-9]+/g).slice(0, 3).every(c => c < 60)")
    assert page.locator('header').bounding_box()['height'] <= 58
    assert page.locator('#moreMenuToggle').bounding_box()['height'] >= 44
    # Fixture values exercise number layout, not model throughput.
    page.evaluate("""showMetrics(panes[0], {
      ttft_ms: 120000, decode_tps: 273.2, peak_tps: 390.4, prefill_tps: 12500,
      prompt_tokens: 262144, completion_tokens: 16384, total_ms: 1200120,
      metric_sources: {peak_tps: 'engine_token_telemetry'}
    })""")
    metrics = page.locator('.metrics').first
    assert metrics.bounding_box()['height'] <= 90, metrics.evaluate("el => [...el.children].map(c => [c.dataset.m,c.getBoundingClientRect().height,getComputedStyle(c).lineHeight,getComputedStyle(c.querySelector('span')||c).lineHeight])")
    expect(metrics.locator('[data-m="tokens"] span')).to_have_text('262144/16384')
    expect(metrics.locator('[data-m="decode"] span')).to_have_text('273.2')
    assert metrics.evaluate("""el => [...el.querySelectorAll('[data-m]')].every(cell => {
      const value = cell.querySelector('span');
      const c = cell.getBoundingClientRect(), v = value.getBoundingClientRect();
      return v.left >= c.left && v.right <= c.right && cell.scrollWidth <= cell.clientWidth;
    })""")
    # Two rows of three. The columns share their left edges.
    for top, bottom in [('ttft', 'prefill'), ('decode', 'tokens'), ('max', 'total')]:
        top_label = metrics.locator(f'[data-m="{top}"] small').bounding_box()
        bottom_label = metrics.locator(f'[data-m="{bottom}"] small').bounding_box()
        assert abs(top_label['x'] - bottom_label['x']) <= 1
        top_cell = metrics.locator(f'[data-m="{top}"]').bounding_box()
        bottom_cell = metrics.locator(f'[data-m="{bottom}"]').bounding_box()
        assert abs(top_cell['width'] - bottom_cell['width']) <= 1
        assert abs(top_label['x'] - top_cell['x'] - 6) <= 1
        assert abs(bottom_label['x'] - bottom_cell['x'] - 6) <= 1
    pane = page.locator('.pane').first
    compare_action(page, '#addPane')  # with two windows each has a button to close it
    page.locator('#paneTabs [role=tab]').first.click()
    assert pane.locator('.pane-head').bounding_box()['height'] <= 108
    assert pane.locator('.eng').bounding_box()['width'] >= 80
    assert pane.locator('.model').bounding_box()['width'] >= 80
    for selector, label in [('.cfg', 'Model options'), ('.clr', 'Clear messages'), ('.rm', 'Close window')]:
        button = pane.locator('.pane-head ' + selector)
        expect(button).to_have_count(1)
        expect(button).to_have_attribute('aria-label', label)
        assert button.bounding_box()['width'] >= 44
        assert button.bounding_box()['height'] >= 44
    pane.locator('.cfg').click()
    expect(page.locator('#param-level')).to_be_visible()
    page.locator('.pop .close').click()
    generate(page, 'Mobile action row conversation'); finished(page)
    pane.locator('.clr').click()
    page.get_by_role('alertdialog').get_by_role('button', name='Clear messages').click()
    page.locator('.pane.active-mobile .rm').click()
    expect(page.locator('.msg.user')).to_have_count(1)  # the other window keeps its messages
    page.locator('.pane .clr').click()
    page.get_by_role('alertdialog').get_by_role('button', name='Clear messages').click()
    expect(page.locator('.msg.user')).to_have_count(0)
    page.reload()
    expect(page.locator('.msg.user')).to_have_count(0)
    compare_action(page, '#addPane')
    expect(page.locator('.pane')).to_have_count(2)
    page.locator('.pane.active-mobile .rm').click()
    expect(page.locator('.pane')).to_have_count(1)
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    expect(page.locator('#prompt')).to_be_in_viewport()
    expect(page.locator('#send')).to_be_in_viewport()


@pytest.mark.critical
def test_legacy_theme_follows_the_system_and_a_choice_survives_reload(page):
    page.set_viewport_size({'width': 390, 'height': 844})
    page.emulate_media(color_scheme='dark')
    # Versions before themeVersion 1 wrote "light" without anybody choosing it.
    page.evaluate("""localStorage.setItem('tqa.ui.v2', JSON.stringify({
      theme: 'light', draft: 'Keep this draft', reasoningVisible: false
    }))""")
    page.reload()
    expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
    expect(page.locator('#prompt')).to_have_value('Keep this draft')
    assert page.evaluate("JSON.parse(localStorage.getItem('tqa.ui.v2')).reasoningVisible") is False
    for theme in ('light', 'dark'):
        go(page, 'settings', 'appearance')
        page.get_by_role('group', name='Theme').get_by_role('button', name=theme.capitalize(), exact=True).click()
        expect(page.locator('html')).to_have_attribute('data-theme', theme)
        go(page, 'chat')
        page.emulate_media(color_scheme='light' if theme == 'dark' else 'dark')  # a choice wins over the system
        page.reload()
        expect(page.locator('html')).to_have_attribute('data-theme', theme)
        expect(page.locator('#prompt')).to_have_value('Keep this draft')
        assert page.evaluate("JSON.parse(localStorage.getItem('tqa.ui.v2')).themeVersion") == 1


@pytest.mark.critical
def test_browser_preferences_are_private_to_each_context(page, browser, arena):
    page.locator('#prompt').fill('Private browser draft')
    go(page, 'settings', 'appearance')
    page.get_by_role('button', name='Dark', exact=True).click()
    page.get_by_role('button', name='Violet', exact=True).click()
    go(page, 'chat')
    theme = page.locator('html').get_attribute('data-theme')
    second = browser.new_context(viewport={'width': 1200, 'height': 800})
    other = second.new_page()
    try:
        other.goto(arena.url)
        expect(other.locator('#prompt')).to_have_value('')
        expect(other.locator('html')).to_have_attribute('data-accent', 'blue')
        page.reload()
        expect(page.locator('#prompt')).to_have_value('Private browser draft')
        expect(page.locator('html')).to_have_attribute('data-theme', theme)
        assert 'Private browser draft' not in arena.get('/api/config').text
    finally:
        second.close()


def test_send_stop_keyboard_and_draft_preservation(page):
    page.locator('#prompt').fill('SLOW LONG keyboard generation')
    page.locator('#prompt').press('Control+Enter')
    expect(page.locator('#stop')).to_be_visible()
    expect(page.locator('#send')).to_be_hidden()
    page.locator('#prompt').fill('Next draft while streaming')
    page.locator('#stop').click()
    expect(page.locator('#send')).to_be_visible()
    expect(page.locator('#prompt')).to_have_value('Next draft while streaming')
    page.reload()
    expect(page.locator('#prompt')).to_have_value('Next draft while streaming')


def test_reasoning_toggle_survives_reload(page):
    generate(page, 'REASON answer'); finished(page)
    expect(page.locator('.think').first).to_contain_text('Fixture reasoning')
    menu_action(page, '#moreReasoning')
    expect(page.locator('.think').first).to_be_hidden()
    page.reload()
    expect(page.locator('.think').first).to_be_hidden()
    menu_action(page, '#moreReasoning')
    expect(page.locator('.think').first).to_be_visible()


def test_testing_a_connection_does_not_save_and_model_is_selectable(page, arena):
    page.locator('.model').first.select_option('fixture-model')
    go(page, 'settings', 'connections')
    before = (arena.data / 'config.json').read_bytes()
    page.locator('#engList .test').first.click()
    expect(page.locator('#engList .stat').first).to_have_text('It works. Models: fixture-model, fixture-vision')
    page.locator('#engList').get_by_role('button', name='Edit').click()
    page.get_by_label('Name', exact=True).fill('Unsaved friendly name')
    page.get_by_role('dialog', name='Edit connection').get_by_role('button', name='Cancel').click()
    expect(page.locator('#engList')).not_to_contain_text('Unsaved friendly name')
    assert (arena.data / 'config.json').read_bytes() == before


def test_message_edit_regenerate_fork_preserves_branch_history(page, arena):
    generate(page, 'Original branch prompt'); finished(page)
    page.locator('.msg.user .message-actions').first.get_by_role('button', name='Edit message').click()
    page.locator('#prompt').fill('Edited branch prompt'); page.locator('#send').click(); finished(page)
    expect(page.locator('.msg.user').last).to_contain_text('Edited branch prompt')
    sessions = arena.get('/api/sessions').json(); session = arena.get('/api/sessions/' + sessions[0]['id']).json()
    assert any(m.get('content') == 'Original branch prompt' for m in session['panes'][0]['branches'])
    page.locator('.msg.asst .message-actions').last.get_by_role('button', name='Try again').click(); finished(page)
    session = arena.get('/api/sessions/' + sessions[0]['id']).json()
    assert len(session['panes'][0]['branches']) >= 6
    original = page.evaluate('sessionId')
    page.locator('.msg.asst .message-actions').last.get_by_role('button', name='More for this message').click()
    page.get_by_role('menuitem', name='Continue in a new chat').click()
    page.wait_for_function('id => sessionId !== id', arg=original)
    expect(page.locator('.msg.user').last).to_contain_text('Edited branch prompt')
    assert len(arena.get('/api/sessions').json()) == 2


def row_menu(page, action):
    page.locator('#sessBody .chat-row').first.get_by_role('button', name=re.compile('Menu for')).click()
    page.get_by_role('menuitem', name=action, exact=True).click()


def test_history_search_rename_export_import_and_delete(page, tmp_path):
    generate(page, 'History unique nebula'); finished(page)
    go(page, 'chats')
    page.locator('#historySearch').fill('unique nebula')
    expect(page.locator('#sessBody .chat-row')).to_have_count(1)
    row_menu(page, 'Rename')
    page.get_by_role('dialog', name='Rename chat').get_by_label('Name').fill('Renamed nebula')
    page.get_by_role('dialog', name='Rename chat').get_by_role('button', name='Save').click()
    expect(page.locator('#sessBody')).to_contain_text('Renamed nebula')
    page.locator('#sessBody .session-open').press('Enter')
    expect(page.locator('#chatTitle')).to_have_text('Renamed nebula')
    go(page, 'chats')
    with page.expect_download() as event:
        row_menu(page, 'Export')
    path = tmp_path / 'conversation.json'; event.value.save_as(path)
    assert json.loads(path.read_text())['version'] == 1
    page.locator('#sessionImportFile').set_input_files(path)
    expect(page.locator('#notice')).to_have_text(re.compile('imported'))
    go(page, 'chats')
    page.locator('#historySearch').fill('')
    expect(page.locator('#sessBody .chat-row')).to_have_count(2)
    row_menu(page, 'Delete chat')
    page.get_by_role('alertdialog').get_by_role('button', name='Delete chat').click()
    expect(page.locator('#sessBody .chat-row')).to_have_count(1)


def test_text_upload_remove_and_send(page, engine):
    page.locator('#fileInput').set_input_files({'name': 'input.txt', 'mimeType': 'text/plain', 'buffer': b'Unique browser attachment'})
    expect(page.locator('#attachments')).to_contain_text('input.txt')
    generate(page, 'Read uploaded text'); finished(page)
    assert 'Unique browser attachment' in json.dumps(engine.requests[-1]['body']['messages'])
    page.locator('#fileInput').set_input_files({'name': 'unused.txt', 'mimeType': 'text/plain', 'buffer': b'Unused attachment'})
    expect(page.locator('#attachments')).to_contain_text('unused.txt')
    page.locator('#attachments button').last.click()
    expect(page.locator('#attachments')).not_to_contain_text('unused.txt')


def test_cdn_failure_uses_plain_text_fallback(page):
    page.context.unroute('https://cdnjs.cloudflare.com/**')
    page.context.route('https://cdnjs.cloudflare.com/**', lambda route: route.abort())
    page.reload()
    generate(page, 'Working without CDN'); finished(page)
    expect(page.locator('.msg.asst').last).to_contain_text('Working without CDN')


def test_scrolling_up_pauses_follow_and_jump_restores_it(page):
    generate(page, 'LONG completed document'); finished(page)
    generate(page, 'SLOW LONG second document')
    expect(page.locator('.pane .dot.run')).to_have_count(1)
    body = page.locator('.pane .body').first
    body.evaluate('(el)=>{el.scrollTop=0;el.dispatchEvent(new Event("scroll"))}')
    expect(page.locator('.jump-latest').first).to_be_visible()
    assert body.evaluate('(el)=>el.scrollTop') < 100
    page.locator('.jump-latest').first.click()
    expect(page.locator('.jump-latest').first).to_be_hidden()
    assert body.evaluate('(el)=>el.scrollHeight-el.scrollTop-el.clientHeight') < 80
    page.locator('#stop').click()


def test_enter_to_send_preference_respects_ime(page, engine):
    prompt = page.locator('#prompt')
    prompt.fill('Shift+Enter starts a new line')
    prompt.press('Shift+Enter')
    assert not engine.requests
    go(page, 'settings', 'chat')
    switch = page.get_by_role('switch', name='Enter sends the message')
    expect(switch).to_be_checked()  # the default
    switch.uncheck()
    go(page, 'chat')
    prompt.fill('Off')
    prompt.press('Enter')
    expect(prompt).to_have_value('Off\n')
    assert not engine.requests
    go(page, 'settings', 'chat')
    switch.check()
    go(page, 'chat')
    page.locator('#prompt').fill('IME still composing')
    page.locator('#prompt').dispatch_event('keydown', {'key': 'Enter', 'code': 'Enter', 'isComposing': True})
    assert not engine.requests
    expect(page.locator('#prompt')).to_have_value('IME still composing')
    page.locator('#prompt').press('Enter'); finished(page)
    assert len(engine.requests) == 1


def test_image_paste_and_drop_attach_real_files(page, engine):
    png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC'
    page.locator('#prompt').evaluate('''(el, png) => {
        const bytes = Uint8Array.from(atob(png), c => c.charCodeAt(0));
        const data = new DataTransfer();
        data.items.add(new File([bytes], 'pasted.png', {type: 'image/png'}));
        const event = new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true});
        // Firefox drops files when constructing a synthetic ClipboardEvent.
        if (!event.clipboardData?.files.length) Object.defineProperty(event, 'clipboardData', {value: data});
        el.dispatchEvent(event);
    }''', png)
    expect(page.locator('#attachments')).to_contain_text('pasted.png')
    page.locator('.comp').evaluate('''(el,png)=>{const bytes=Uint8Array.from(atob(png),c=>c.charCodeAt(0));const data=new DataTransfer();data.items.add(new File([bytes],'dropped.png',{type:'image/png'}));el.dispatchEvent(new DragEvent('drop',{dataTransfer:data,bubbles:true,cancelable:true}))}''', png)
    expect(page.locator('#attachments')).to_contain_text('dropped.png')
    generate(page, 'Describe pasted and dropped images'); finished(page)
    sent = engine.requests[-1]['body']['messages'][-1]['content']
    assert len([p for p in sent if p['type'] == 'image_url']) == 2


def test_many_searches_are_one_line_with_the_sites_behind_it(page):
    page.locator('#toolMenuToggle').click()
    page.get_by_role('menuitemcheckbox', name='Web search').click()
    page.keyboard.press('Escape')
    generate(page, 'TOOL_AGAIN user feedback'); finished(page)
    for again in (False, True):
        if again:
            page.reload()
        line = page.locator('.toolc')
        expect(line).to_have_count(1)
        expect(line.locator('summary')).to_have_text(re.compile('Searched the web.*1 source$'))
        expect(line.locator('summary .site-icon')).to_have_count(1)
        expect(line.locator('.search').first).not_to_be_visible()
        line.locator('summary').click()
        expect(line.locator('.search')).to_have_count(4)
        expect(line.locator('.citation').first).to_be_visible()
        expect(page.locator('.msg.asst').last).to_contain_text('user feedback')
        expect(page.get_by_text('Failed', exact=True)).to_have_count(0)
    page.locator('.msg.asst').last.get_by_role('button', name='Try again').click(); finished(page)
    expect(page.locator('.msg.user .message-text')).to_have_text(['TOOL_AGAIN user feedback'])  # not a search result


def test_tool_results_have_clickable_citations_and_survive_reload(page):
    page.locator('#toolMenuToggle').click()
    page.get_by_role('menuitemcheckbox', name='Web search').click()
    page.keyboard.press('Escape')
    generate(page, 'TOOL search references'); finished(page)
    expect(page.locator('.toolc').first).to_be_visible()
    page.locator('.toolc summary').first.click()
    citation = page.locator('.citation').first
    expect(citation).to_have_attribute('href', 'https://example.com/0')
    expect(citation).to_have_attribute('rel', 'noopener noreferrer')
    page.reload()
    expect(page.locator('.toolc')).to_have_count(1)
    expect(page.locator('.toolc summary')).to_contain_text('Searched the web')
    page.locator('.toolc summary').click()
    expect(page.locator('.citation')).to_have_attribute('href', 'https://example.com/0')
    generate(page, 'Followup references'); finished(page)
    expect(page.locator('.msg.asst').last).to_contain_text('Followup references')


def test_pane_reorder_and_remove_keep_histories_attached_to_stable_ids(page, arena):
    compare_action(page, '#addPane')
    generate(page, 'Both stable pane histories'); finished(page)
    panes = page.locator('.pane'); first = panes.nth(0).get_attribute('data-pane-id'); second = panes.nth(1).get_attribute('data-pane-id')
    panes.nth(1).locator('.cfg').click()
    page.get_by_role('button', name='Move left').click()
    assert page.locator('.pane').first.get_attribute('data-pane-id') == second
    page.locator(f'.pane[data-pane-id="{first}"] .rm').click()
    page.reload()
    expect(page.locator('.pane')).to_have_count(1)
    assert page.locator('.pane').first.get_attribute('data-pane-id') == second
    expect(page.locator('.msg.asst')).to_contain_text('Both stable pane histories')


def test_sampling_parameters_from_ui_reach_engine(page, engine):
    page.locator('.cfg').first.click()
    page.locator('#param-temperature').fill('0.2')
    page.locator('#param-max_tokens').fill('123')
    page.locator('#param-system').fill('A UI system instruction')
    page.locator('.pop .close').click()
    generate(page, 'UI parameter forwarding'); finished(page)
    assert engine.requests[-1]['body']['temperature'] == .2
    assert engine.requests[-1]['body']['max_tokens'] == 123
    system = engine.requests[-1]['body']['messages'][0]
    assert system['role'] == 'system'
    assert system['content'].endswith('\nA UI system instruction')
    assert 'No tools are enabled for this turn' in system['content']


def test_missing_usage_shows_unavailable_exact_rates(page):
    generate(page, 'NO_USAGE unknown token counts'); finished(page)
    expect(page.locator('[data-m="tokens"] span')).to_have_text('?/?')
    expect(page.locator('[data-m="decode"] span')).to_have_text('-')
    expect(page.locator('[data-m="max"] span')).to_have_text('-')
    assert page.locator('.metrics .best').count() == 0


def test_failed_response_offers_retry_without_duplicate_original_turn(page, arena):
    generate(page, 'HTTP_ERROR visible failure'); finished(page)
    expect(page.locator('.msg.asst .err').first).to_contain_text('503')
    page.reload()
    expect(page.locator('.msg.asst .err').first).to_contain_text('503')
    page.locator('.msg.asst').get_by_role('button', name='Try again').last.click(); finished(page)
    session = arena.get('/api/sessions/' + arena.get('/api/sessions').json()[0]['id']).json()
    assert len(session['panes'][0]['history']) == 2
    assert len(session['panes'][0]['branches']) >= 3


def test_generic_engine_is_not_sent_unsupported_reasoning_controls(page, arena, engine):
    config = arena.get('/api/config').json()
    config['engines'][0].pop('capabilities', None)
    httpx.put(arena.url + '/api/config', json=config).raise_for_status()
    page.reload()
    expect(page.locator('#composerThink')).to_be_disabled()
    generate(page, 'STRICT_FLAGS generic engine'); finished(page)
    expect(page.locator('.msg.asst').last).to_contain_text('STRICT_FLAGS generic engine')
    sent = engine.requests[-1]['body']
    assert 'chat_template_kwargs' not in sent
    assert 'reasoning_effort' not in sent
    assert 'thinking_budget' not in sent


@pytest.mark.critical
@pytest.mark.parametrize('width', [360, 390, 430])
def test_mobile_artifact_actions_keep_their_words_and_primary_actions_stay_reachable(page, width):
    page.set_viewport_size({'width': width, 'height': 844})
    generate(page, 'SVG square'); finished(page)
    preview = page.locator('.cbar').first.get_by_role('button', name='Preview', exact=True)
    assert preview.inner_text().strip() == 'Preview'
    assert preview.bounding_box()['height'] >= 44
    preview.click()
    for selector in ('#previewChat', '#mEdit', '#mClose'):
        button = page.locator(selector)
        expect(button).to_be_in_viewport()
        box = button.bounding_box()
        assert box['width'] >= 44 and box['height'] >= 44
        assert button.get_attribute('aria-label') or button.inner_text().strip()
    page.locator('#previewChat').click()  # back to the messages, and to the preview again
    expect(page.locator('#prompt')).to_be_focused()
    page.locator('#artifactPreview').click()
    page.locator('#mEdit').click()  # the chat comes to the front, with the way out beside it
    for selector in ('#artifactPreview', '#finishComposer', '#prompt'):
        expect(page.locator(selector)).to_be_in_viewport()
    page.locator('#finishComposer').click()
    expect(page.locator('#finishComposer')).to_be_hidden()
    page.locator('#artifactPreview').click()
    page.locator('#mClose').click()
    expect(page.locator('#modal')).not_to_have_class(re.compile(r'(?:^|\s)open(?:\s|$)'))


def test_closed_stable_window_is_not_resurrected_on_reload(page, arena):
    compare_action(page, '#addPane')
    generate(page, 'Both panes saved before closing'); finished(page)
    page.locator('.pane').last.locator('.rm').click()
    expect(page.locator('.pane')).to_have_count(1)
    page.reload()
    expect(page.locator('.pane')).to_have_count(1)
