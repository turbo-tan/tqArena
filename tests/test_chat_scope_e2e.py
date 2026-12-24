"""The project folder and the tools belong to one chat. Add-ins only says what tqArena offers at all."""
import json
import os
from pathlib import Path
import sys

import pytest
from playwright.sync_api import expect

from conftest import compare_action, go, open_listed, show_sidebar
from test_regressions_e2e import finished, generate

pytestmark = [pytest.mark.e2e, pytest.mark.critical]

READ = {'ws_list_dir', 'ws_read_file', 'ws_grep'}
CHANGE = READ | {'ws_write_file', 'ws_run'}


def offered(engine):
    """The tools that went to the model with the last message."""
    return {t['function']['name'] for t in engine.requests[-1]['body'].get('tools', [])}


def ask(page, text):
    generate(page, text)
    finished(page)
    return page.evaluate('sessionId')


def new_chat(page):
    show_sidebar(page)
    page.locator('#sidebarNew').click()
    expect(page.locator('.msg')).to_have_count(0)


def plus(page):
    page.locator('#toolMenuToggle').click()
    return page.locator('#toolMenu')


def switch(page, name):
    menu = plus(page)
    menu.get_by_role('menuitemcheckbox', name=name).click()
    page.keyboard.press('Escape')


def folder_menu(page, name):
    """One line of the menu behind the folder beside the + button."""
    page.locator('#projectFolder').click()
    page.get_by_role('menu', name='Project folder').get_by_role('menuitem', name=name).click()


def choose_folder(page, folder, mode):
    plus(page).locator('.attach-workspace').click()
    fill_folder(page, folder, mode)


def fill_folder(page, folder, mode):
    page.locator('#wsPathInput').fill(str(folder))
    page.locator('#wsModeSelect').select_option(mode)
    page.locator('#wsPickerApply').click()
    expect(page.locator('#workspacePicker')).to_be_hidden()


def folders(tmp_path, *names):
    for name in names:
        (tmp_path / name).mkdir()
    return [tmp_path / name for name in names]


def second_browser(browser, arena):
    context = browser.new_context(viewport={'width': 1280, 'height': 900})
    other = context.new_page()
    other.goto(arena.url)
    other.locator('.pane').first.wait_for()
    return other


def test_folder_and_mode_stay_in_their_chat(page, arena, engine, browser, tmp_path):
    first, second = folders(tmp_path, 'first_repo', 'second_repo')
    chip = page.locator('#projectFolder')
    choose_folder(page, first, 'edit')
    expect(chip).to_contain_text('first_repo (can change files)')
    one = ask(page, 'Question in the first chat')
    assert offered(engine) == CHANGE

    # The most serious case: the right to change files must not follow into a new chat.
    new_chat(page)
    expect(chip).to_be_hidden()
    two = ask(page, 'Question in the second chat')
    assert offered(engine) == set()
    choose_folder(page, second, 'readonly')
    ask(page, 'And now with a folder')
    assert offered(engine) == READ and str(second) in engine.requests[-1]['body']['messages'][0]['content']

    open_listed(page, one)
    expect(chip).to_contain_text('first_repo (can change files)')
    open_listed(page, two)
    expect(chip).to_contain_text('second_repo (read only)')
    page.reload()
    expect(chip).to_contain_text('second_repo (read only)')
    arena.restart()
    page.reload()
    expect(chip).to_contain_text('second_repo (read only)')

    other = second_browser(browser, arena)
    try:
        expect(other.locator('#projectFolder')).to_be_hidden()
        open_listed(other, one)
        expect(other.locator('#projectFolder')).to_contain_text('first_repo (can change files)')
        open_listed(other, two)
        expect(other.locator('#projectFolder')).to_contain_text('second_repo (read only)')
        generate(other, 'From another browser')
        expect(other.locator('.msg.asst')).to_have_count(3)
        finished(other)
        assert offered(engine) == READ
    finally:
        other.context.close()


def test_tools_stay_in_their_chat(page, arena, engine, browser):
    chips = page.locator('#toolChips')
    switch(page, 'Web search')
    one = ask(page, 'Question with search')
    assert offered(engine) == {'web_search'}
    new_chat(page)
    expect(chips).to_be_empty()
    two = ask(page, 'Question without tools')
    assert offered(engine) == set()
    switch(page, 'Checklist')
    ask(page, 'Question with a checklist')
    assert offered(engine) == {'todo'}

    open_listed(page, one)
    expect(chips).to_have_text('Web search')
    page.reload()
    expect(chips).to_have_text('Web search')
    # The cross on the chip is the same switch, and "off" is kept as well.
    page.get_by_role('button', name='Switch off Web search').click()
    expect(chips).to_be_empty()
    arena.restart()
    page.reload()
    expect(page.locator('.msg.asst')).to_have_count(1)
    expect(chips).to_be_empty()

    other = second_browser(browser, arena)
    try:
        expect(other.locator('#toolChips')).to_be_empty()
        open_listed(other, two)
        expect(other.locator('#toolChips')).to_have_text('Checklist')
    finally:
        other.context.close()


def test_windows_of_one_chat_keep_their_own_tools_in_another_browser(page, arena, browser):
    switch(page, 'Web search')
    compare_action(page, '#addPane')
    expect(page.locator('.pane')).to_have_count(2)
    page.locator('.pane').nth(1).locator('.cfg').click()
    page.locator('.profile-tools summary').click()
    expect(page.locator('[data-pane-tool="web_search"]')).to_be_checked()  # a new window starts like the chat
    page.locator('[data-pane-tool="web_search"]').uncheck()
    page.locator('[data-pane-tool="todo"]').check()
    page.get_by_role('button', name='Close', exact=True).click()
    generate(page, 'Compare')
    expect(page.locator('.msg.asst')).to_have_count(2)
    finished(page)
    sid = page.evaluate('sessionId')
    other = second_browser(browser, arena)
    try:
        open_listed(other, sid)
        expect(other.locator('.pane')).to_have_count(2)
        expect(other.locator('#toolChips .chip')).to_have_count(2)
        assert other.evaluate('panes.map(p => p.tools)') == [['web_search'], ['todo']]
    finally:
        other.context.close()


def test_what_an_older_version_kept_in_the_browser_is_not_used(page, arena, engine, tmp_path):
    folder, = folders(tmp_path, 'old_repo')
    ask(page, 'An old chat')
    page.evaluate('''folder => {
        const ui = JSON.parse(localStorage.getItem('tqa.ui.v2'));
        Object.assign(ui, {tools: ['web_search'], workdir: folder, workspaceMode: 'edit'});
        ui.panes.forEach(pane => { pane.tools = ['web_search', 'todo']; });
        localStorage.setItem('tqa.ui.v2', JSON.stringify(ui));
    }''', str(folder))
    # The page writes its own state when it closes a chat; a second page starts from what is in the browser now.
    other = page.context.new_page()
    other.goto(arena.url)
    expect(other.locator('.msg.asst')).to_have_count(1)
    expect(other.locator('#projectFolder')).to_be_hidden()
    expect(other.locator('#toolChips')).to_be_empty()
    generate(other, 'Go on')
    expect(other.locator('.msg.asst')).to_have_count(2)
    finished(other)
    assert offered(engine) == set()
    other.close()


@pytest.mark.parametrize('width', [390, 1280])
def test_plus_menu_switches_the_folder_of_this_chat(page, arena, engine, tmp_path, width):
    page.set_viewport_size({'width': width, 'height': 844})
    repo, = folders(tmp_path, 'plus_repo')
    entry = page.locator('#toolMenu').get_by_role('menuitemcheckbox', name='Project folder')
    change = page.locator('#projectFolder')
    plus(page)
    expect(entry).to_have_attribute('aria-checked', 'false')
    expect(change).to_be_hidden()
    entry.click()
    fill_folder(page, repo, 'readonly')
    plus(page)
    expect(entry).to_have_attribute('aria-checked', 'true')
    expect(entry).to_contain_text('plus_repo')
    expect(entry).to_contain_text('read only')
    page.keyboard.press('Escape')
    folder_menu(page, 'Change folder or access')
    expect(page.locator('#wsPathInput')).to_have_value(str(repo))
    fill_folder(page, repo, 'edit')
    plus(page)
    expect(entry).to_contain_text('can change files')
    entry.click()
    page.keyboard.press('Escape')
    expect(page.locator('#projectFolder')).to_be_hidden()
    page.reload()
    plus(page)
    expect(entry).to_have_attribute('aria-checked', 'false')
    page.keyboard.press('Escape')
    ask(page, 'Without a folder')
    assert offered(engine) == set()


def test_off_and_on_again_reach_the_server_in_that_order(page, arena, engine, tmp_path):
    repo, = folders(tmp_path, 'quick_repo')
    choose_folder(page, repo, 'readonly')
    held = []

    def slow_off(route):
        if route.request.method == 'PUT' and route.request.post_data_json.get('workspace_mode') == 'off':
            held.append(route)
        else:
            route.continue_()
    page.route('**/settings', slow_off)
    folder_menu(page, 'Stop using this folder')
    plus(page).locator('.attach-workspace').click()
    page.locator('#wsPathInput').fill(str(repo))
    page.locator('#wsModeSelect').select_option('edit')
    page.locator('#wsPickerApply').click()
    page.wait_for_timeout(500)  # long enough for a save that does not wait for the one before
    held.pop().continue_()
    expect(page.locator('#projectFolder')).to_contain_text('quick_repo (can change files)')
    ask(page, 'With the folder')
    assert offered(engine) == CHANGE


def test_a_folder_that_is_not_allowed_is_refused_in_the_dialog(page, arena):
    plus(page).locator('.attach-workspace').click()
    page.locator('#wsPathInput').fill('/etc')
    page.locator('#wsModeSelect').select_option('edit')
    page.locator('#wsPickerApply').click()
    expect(page.locator('#wsPickerError')).to_contain_text('This folder can not be used. Choose one inside /')
    expect(page.locator('#workspacePicker')).to_be_visible()
    page.locator('#wsPickerClose').click()
    expect(page.locator('#projectFolder')).to_be_hidden()


def test_a_tool_that_is_off_in_add_ins_is_gone_from_every_chat(page, arena, engine, browser):
    config = arena.get('/api/config').json()
    config['mcp_servers'] = [{'id': 'echo', 'name': 'Echo tools', 'transport': 'stdio', 'enabled': True,
                              'command': os.environ.get('ARENA_TEST_PYTHON', sys.executable), 'args': [str(Path(__file__).with_name('mcp_fixture.py'))]}]
    assert arena.put('/api/config', config).status_code == 200
    page.reload()
    for name in ('Web search', 'Echo tools'):
        switch(page, name)
    sid = ask(page, 'With both')
    assert {'web_search', 'echo__echo'} <= offered(engine)
    stale = second_browser(browser, arena)  # still has the old settings
    try:
        open_listed(stale, sid)
        expect(stale.locator('#toolChips .chip')).to_have_count(2)
        go(page, 'addins')
        for name in ('Web search', 'Echo tools', 'Project folder'):
            toggle = page.get_by_role('article', name=name).get_by_role('switch')
            toggle.uncheck()
            expect(toggle).to_be_enabled()
            expect(page.get_by_role('article', name=name).locator('.status')).to_have_text('Off')
        go(page, 'chat')
        expect(page.locator('#toolChips')).to_be_empty()
        menu = plus(page)
        for name in ('Web search', 'Echo tools', 'Project folder'):
            expect(menu.get_by_role('menuitemcheckbox', name=name)).to_have_count(0)
        expect(menu.get_by_role('menuitemcheckbox', name='Checklist')).to_be_visible()
        page.keyboard.press('Escape')
        ask(page, 'Without')
        assert offered(engine) == set()
        # Another page that has not heard of it yet is refused by the server, in words.
        before = len(engine.requests)
        stale.evaluate("cfg.tools_off = []; cfg.mcp_servers.forEach(server => { server.enabled = true; })")
        generate(stale, 'From a page that is behind')
        expect(stale.locator('#notice')).to_contain_text('Web search is switched off')
        expect(stale.locator('#prompt')).to_have_value('From a page that is behind')  # not lost
        assert len(engine.requests) == before
        # A choice of the chat is kept: it is there again when the tool is offered again.
        go(page, 'addins')
        page.get_by_role('article', name='Web search').get_by_role('switch').check()
        expect(page.get_by_role('article', name='Web search').get_by_role('switch')).to_be_enabled()
        go(page, 'chat')
        expect(page.locator('#toolChips')).to_have_text('Web search')
    finally:
        stale.context.close()


def test_add_ins_has_switches_for_tqarena_and_nothing_for_one_chat(page, arena, engine):
    engine.image_models = True
    page.reload()
    go(page, 'addins')
    home = page.locator('#addinsHome')
    tools = page.locator('#addinTools')
    expect(tools.get_by_role('article')).to_have_count(6)
    for card in tools.get_by_role('article').all():
        expect(card.get_by_role('switch')).to_be_checked()
    expect(home.get_by_role('button', name='this chat')).to_have_count(0)
    expect(home.get_by_role('button', name='Choose a folder')).to_have_count(0)
    expect(home).to_contain_text('press + in the chat')
    page.reload()
    tools.get_by_role('article', name='Checklist').get_by_role('switch').uncheck()
    expect(tools.get_by_role('article', name='Checklist').locator('.status')).to_have_text('Off')
    page.reload()
    expect(tools.get_by_role('article', name='Checklist').get_by_role('switch')).not_to_be_checked()


def test_continue_in_a_new_chat_starts_without_folder_and_tools(page, arena, engine, tmp_path):
    repo, = folders(tmp_path, 'fork_repo')
    choose_folder(page, repo, 'edit')
    switch(page, 'Web search')
    one = ask(page, 'The first chat')
    page.locator('.msg.asst').get_by_role('button', name='More for this message').click()
    page.get_by_role('menuitem', name='Continue in a new chat').click()
    page.wait_for_function('id => sessionId !== id', arg=one)
    expect(page.locator('#projectFolder')).to_be_hidden()
    expect(page.locator('#toolChips')).to_be_empty()
    expect(page.locator('#notice')).to_contain_text('off in this new chat')
    generate(page, 'Go on here')
    expect(page.locator('.msg.asst')).to_have_count(2)
    finished(page)
    assert offered(engine) == set()
    open_listed(page, one)
    expect(page.locator('#projectFolder')).to_contain_text('fork_repo (can change files)')


def test_a_message_keeps_the_settings_it_was_sent_with(page, arena, engine, tmp_path):
    repo, = folders(tmp_path, 'sent_repo')
    one = ask(page, 'A chat without anything')
    new_chat(page)
    choose_folder(page, repo, 'edit')
    switch(page, 'Web search')
    generate(page, 'HELD while settings change')
    expect(page.locator('.msg.asst')).to_contain_text('Held.')
    switch(page, 'Web search')
    folder_menu(page, 'Stop using this folder')
    # Another chat cannot be opened while the answer comes, so the two never mix.
    open_listed(page, one)
    expect(page.locator('#notice')).to_contain_text('before you open another chat')
    engine.release.set()
    finished(page)
    two = page.evaluate('sessionId')
    assert two != one
    assert offered(engine) == CHANGE | {'web_search'}
    assert arena.get('/api/runs').json()[0]['tools'] == ['web_search']
    page.reload()
    expect(page.locator('.msg.asst')).to_have_count(1)
    expect(page.locator('#toolChips')).to_be_empty()
    expect(page.locator('#projectFolder')).to_be_hidden()
    assert [arena.get(f'/api/sessions/{sid}').json()['settings']['workspace_mode'] for sid in (one, two)] == ['off', 'off']


def test_a_chat_opened_while_a_message_is_prepared_does_not_get_it(page, arena, engine, tmp_path):
    repo, = folders(tmp_path, 'waiting_repo')
    choose_folder(page, repo, 'edit')
    one = ask(page, 'A chat that may change files')
    new_chat(page)
    held = []
    page.route('**/api/attachments/link', lambda route: held.append(route))
    generate(page, 'Read ' + engine.url.replace('/v1', '/linked-page'))
    page.wait_for_function('uploading === true')
    before = len(engine.requests)
    open_listed(page, one)
    expect(page.locator('#projectFolder')).to_contain_text('waiting_repo')
    held.pop().continue_()
    expect(page.locator('#notice')).to_contain_text('not sent')
    assert len(engine.requests) == before
    assert len(arena.get('/api/sessions/' + one).json()['panes'][0]['history']) == 2


def test_pictures_that_are_off_are_not_offered_for_one_message_either(page, arena, engine):
    engine.image_models = True
    config = arena.get('/api/config').json()
    assert arena.put('/api/config', {**config, 'image_server': engine.url, 'tools_off': ['generate_image']}).status_code == 200
    page.reload()
    generate(page, 'draw a small red fox')
    card = page.get_by_role('group', name='Pictures are switched off')
    expect(card).to_be_visible()
    assert not any('fox' in json.dumps(r['body']) for r in engine.requests)
    card.get_by_role('button', name='Send as text').click()
    finished(page)
    assert offered(engine) == set()


def test_the_folder_dialog_closes_when_another_chat_opens(page, arena, engine, tmp_path):
    repo, = folders(tmp_path, 'dialog_repo')
    clean = ask(page, 'A chat without a folder')
    new_chat(page)
    choose_folder(page, repo, 'edit')
    ask(page, 'A chat that may change files')
    held = []
    page.route(f'**/api/sessions/{clean}', lambda route: held.append(route))
    with page.expect_request(f'**/api/sessions/{clean}'):
        open_listed(page, clean)
    folder_menu(page, 'Change folder or access')
    expect(page.locator('#workspacePicker')).to_be_visible()
    held.pop().continue_()
    page.wait_for_function('id => sessionId === id', arg=clean)
    expect(page.locator('#workspacePicker')).to_be_hidden()
    expect(page.locator('#projectFolder')).to_be_hidden()
    assert arena.get(f'/api/sessions/{clean}/settings').json()['workspace_mode'] == 'off'
    ask(page, 'Still without a folder')
    assert offered(engine) == set()


def test_the_list_of_chats_shows_which_chat_has_a_folder(page, arena, tmp_path):
    repo, = folders(tmp_path, 'listed_repo')
    plain = ask(page, 'Without a folder')
    new_chat(page)
    choose_folder(page, repo, 'edit')
    one = ask(page, 'With a folder')
    row = page.locator(f'.side-row[data-id="{one}"] .side-folder')
    expect(row).to_have_attribute('data-mode', 'edit')
    expect(row).to_have_attribute('title', f'{repo}\nThe model can change files')
    expect(page.locator(f'.side-row[data-id="{plain}"] .side-folder')).to_have_count(0)
    open_listed(page, plain)
    expect(page.locator('#projectFolder')).to_be_hidden()
    page.reload()
    row.click()  # of a chat that is not open: it is opened first
    page.get_by_role('menu', name='Project folder').get_by_role('menuitem', name='Stop using').click()
    page.wait_for_function('id => sessionId === id', arg=one)
    expect(row).to_have_count(0)
    expect(page.locator('#projectFolder')).to_be_hidden()
    page.wait_for_timeout(300)
    assert arena.get(f'/api/sessions/{one}/settings').json()['workspace_mode'] == 'off'


def test_enter_in_the_folder_dialog_uses_the_folder(page, arena, tmp_path):
    repo, = folders(tmp_path, 'enter_repo')
    plus(page).locator('.attach-workspace').click()
    page.locator('#wsPathInput').fill(str(repo))
    page.locator('#wsPathInput').press('Enter')
    expect(page.locator('#workspacePicker')).to_be_hidden()
    expect(page.locator('#projectFolder')).to_contain_text('enter_repo (read only)')


def test_the_project_folder_is_first_and_in_view_on_a_low_phone(page, arena):
    page.set_viewport_size({'width': 390, 'height': 600})
    menu = plus(page)
    entry = menu.get_by_role('menuitemcheckbox', name='Project folder')
    assert menu.get_by_role('menuitemcheckbox').first.get_attribute('data-tool') == 'folder'
    expect(entry).to_be_in_viewport(ratio=1)


def test_going_away_and_back_does_not_send_with_the_old_tools(page, arena, engine):
    other = ask(page, 'Another chat')
    new_chat(page)
    one = ask(page, 'This chat')
    switch(page, 'Web search')
    held = []
    page.route('**/api/attachments/link', lambda route: held.append(route))
    generate(page, 'Read ' + engine.url.replace('/v1', '/linked-page'))
    page.wait_for_function('uploading === true')
    for sid in (other, one):
        open_listed(page, sid)
        page.wait_for_function('id => sessionId === id', arg=sid)
    switch(page, 'Web search')
    before = len(engine.requests)
    held.pop().continue_()
    expect(page.locator('#notice')).to_contain_text('not sent')
    assert len(engine.requests) == before
    assert len(arena.get('/api/sessions/' + one).json()['panes'][0]['history']) == 2


def test_a_tool_that_was_switched_off_in_another_tab_is_not_used(page, arena, engine):
    switch(page, 'Web search')
    sid = ask(page, 'With search')
    other = page.context.new_page()
    other.goto(arena.url)
    expect(other.locator('#toolChips')).to_have_text('Web search')
    with page.expect_response(lambda r: r.url.endswith('/settings') and r.request.method == 'PUT'):
        switch(page, 'Web search')
    before = len(engine.requests)
    generate(other, 'From the tab that is behind')
    expect(other.locator('#notice')).to_contain_text('Reload the page')
    expect(other.locator('#prompt')).to_have_value('From the tab that is behind')
    assert len(engine.requests) == before
    other.reload()
    expect(other.locator('#toolChips')).to_be_empty()
    expect(other.locator('#prompt')).to_have_value('From the tab that is behind')
    assert other.evaluate('sessionId') == sid
    other.close()


def test_a_message_waits_until_its_tools_are_saved(page, arena, engine):
    ask(page, 'First')
    switch(page, 'Checklist')
    held = []
    page.route('**/settings', lambda route: held.append(route) if route.request.method == 'PUT' else route.continue_())
    switch(page, 'Web search')
    before = len(engine.requests)
    generate(page, 'Right after the switch')
    page.wait_for_timeout(400)
    assert len(engine.requests) == before
    held.pop().continue_()
    expect(page.locator('.msg.asst')).to_have_count(2)
    finished(page)
    assert offered(engine) == {'todo', 'web_search'}


def test_a_new_chat_does_not_get_the_messages_of_the_one_before(page, arena, engine):
    held = []
    page.route('**/api/sessions/*', lambda route: held.append(route) if route.request.method == 'GET' and not held else route.continue_())
    generate(page, 'Only in the old chat')
    page.wait_for_function('panes.every(p => !p.ctrl && p.runId)')
    page.wait_for_timeout(200)
    assert held
    new_chat(page)
    with page.expect_response('**/api/sessions/*'):
        held[0].continue_()
    page.wait_for_timeout(300)
    expect(page.locator('.msg')).to_have_count(0)
    ask(page, 'In the new chat')
    assert 'Only in the old chat' not in json.dumps(engine.requests[-1]['body'])


def test_asking_for_a_fix_stays_in_its_chat(page, arena, engine, tmp_path):
    page.set_viewport_size({'width': 1440, 'height': 900})
    repo, = folders(tmp_path, 'fix_repo')
    choose_folder(page, repo, 'edit')
    other = ask(page, 'A chat that may change files')
    new_chat(page)
    ask(page, 'BROKEN SCENE')
    fix = page.locator('#previewFix')
    expect(fix).to_be_visible(timeout=20000)
    # The user changed the code, so it is saved first, and that takes a moment.
    page.evaluate("document.querySelector('#mCode').value += '<!-- mine -->'")
    held = []
    page.route('**/artifacts', lambda route: held.append(route))
    with page.expect_request('**/artifacts'):
        fix.click()
    open_listed(page, other)
    page.wait_for_function('id => sessionId === id', arg=other)
    before = len(engine.requests)
    held.pop().continue_()
    expect(page.locator('#notice')).to_contain_text('not sent')
    assert len(engine.requests) == before


def test_tools_stay_when_the_chat_gets_another_model(page, arena, engine, tmp_path):
    repo, = folders(tmp_path, 'model_repo')
    for model, tools in (('fixture-model', ['memory']), ('fixture-vision', ['todo'])):
        made = arena.post('/api/profiles', {'name': 'Default ' + model, 'engine': 'fixture', 'model': model, 'params': {'temperature': .3}, 'tools': tools, 'default': True})
        assert made.status_code == 201
    page.reload()
    new_chat(page)
    chips = page.locator('#toolChips')
    choose = page.locator('.pane .model').first.select_option
    # Nothing was chosen in this new chat yet, so it follows the default of the model.
    choose('fixture-vision')
    expect(chips).to_have_text('Checklist')
    choose('fixture-model')
    expect(chips).to_have_text('Earlier messages')
    switch(page, 'Earlier messages')
    switch(page, 'Web search')
    choose_folder(page, repo, 'readonly')
    choose('fixture-vision')
    expect(chips).to_have_text('Web search')
    ask(page, 'Question to the other model')
    assert engine.requests[-1]['body']['model'] == 'fixture-vision' and engine.requests[-1]['body']['temperature'] == .3
    assert offered(engine) == READ | {'web_search'}
    # A window that is added to this chat starts like the chat, not like the default of the model.
    compare_action(page, '#addPane')
    expect(page.locator('.pane')).to_have_count(2)
    assert page.evaluate('panes.map(p => p.tools)') == [['web_search'], ['web_search']]
    # Off stays off as well.
    page.locator('.pane').nth(1).locator('.rm').click()
    expect(page.locator('.pane')).to_have_count(1)
    switch(page, 'Web search')
    choose('fixture-model')
    expect(chips).to_be_empty()
    page.reload()
    expect(page.locator('.msg.asst')).to_have_count(1)
    expect(chips).to_be_empty()


def test_a_link_in_a_message_is_an_attachment_and_the_card_says_so(page, arena, engine):
    config = arena.get('/api/config').json()
    assert arena.put('/api/config', {**config, 'tools_off': ['web_extract']}).status_code == 200
    page.reload()
    go(page, 'addins')
    expect(page.get_by_role('article', name='Read web pages')).to_contain_text('Links in your own messages are always read, as attachments.')
    go(page, 'chat')
    generate(page, 'Read ' + engine.url.replace('/v1', '/linked-page'))
    expect(page.locator('.msg.asst')).to_contain_text('Fixture response')
    finished(page)
    assert 'Evidence from the attached public page' in json.dumps(engine.requests[-1]['body']) and offered(engine) == set()
