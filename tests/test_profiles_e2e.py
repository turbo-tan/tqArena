from conftest import choose_model, compare_action, go
import json
import shlex
import os
import sys
from pathlib import Path
import pytest
from playwright.sync_api import expect
from test_regressions_e2e import generate, finished

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


@pytest.mark.parametrize('width', [390, 1280])
def test_model_profiles_save_reload_switch_new_chat_and_tools(page, arena, engine, width):
    page.set_viewport_size({'width': width, 'height': 900})
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.locator('.cfg').click()
    page.locator('.profile-name').fill('Precise')
    page.locator('.profile-default').check()
    page.locator('#param-temperature').fill('0.2')
    page.locator('#param-max_tokens').fill('123')
    page.get_by_role('button', name='Save model profile', exact=True).click()
    expect(page.locator('.profile-status')).to_have_text('Saved')
    assert arena.get('/api/profiles').json()['profiles'][0]['params']['temperature'] == .2
    page.locator('#param-temperature').fill('0.8')
    expect(page.locator('.profile-status')).to_contain_text('Changed')
    page.reload()
    page.locator('.cfg').click()
    expect(page.locator('#param-temperature')).to_have_value('0.8')
    expect(page.locator('.profile-status')).to_contain_text('Changed')
    page.get_by_role('button', name='Close', exact=True).click()
    page.locator('.model').select_option('fixture-vision')
    page.locator('.cfg').click()
    expect(page.locator('.profile-select option')).to_have_count(1)
    expect(page.locator('#param-temperature')).to_have_value('0.6')
    page.get_by_role('button', name='Close', exact=True).click()
    page.locator('.model').select_option('fixture-model')
    page.locator('.cfg').click()
    expect(page.locator('#param-temperature')).to_have_value('0.2')
    page.get_by_role('button', name='Close', exact=True).click()
    page.locator('#prompt').fill('First conversation')
    generate(page, 'First conversation'); finished(page)
    page.locator('.clr').click()
    page.get_by_role('alertdialog').get_by_role('button', name='Clear messages').click()
    expect(page.locator('.msg')).to_have_count(0)
    page.locator('.cfg').click()
    expect(page.locator('.profile-status')).to_have_text('Saved')
    assert page.locator('.pop').bounding_box()['x'] >= 0
    assert page.locator('.pop').evaluate('el => el.scrollWidth <= el.clientWidth')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.get_by_role('button', name='Close', exact=True).click()
    # A fresh browser gets the server default, not stale chat/browser settings.
    page.evaluate("localStorage.removeItem('tqa.ui.v2')")
    page.reload(); page.locator('.cfg').click()
    expect(page.locator('#param-temperature')).to_have_value('0.2')
    expect(page.locator('.profile-status')).to_have_text('Saved')
    page.get_by_role('button', name='Close', exact=True).click()
    assert not errors


def test_saved_profile_tools_are_used_by_model_and_remain_after_restart(page, arena, engine):
    # Persisted on the server; UI loads it without a browser profile copy.
    result = arena.post('/api/profiles', {'engine':'fixture', 'model':'fixture-model',
        'name':'Research', 'params':{'temperature':.2,'max_tokens':128},
        'tools':['web_search'], 'default':True})
    assert result.status_code == 201
    arena.restart()
    page.evaluate("localStorage.removeItem('tqa.ui.v2')")
    page.reload()
    generate(page, 'TOOL find sources'); finished(page)
    assert engine.requests[-1]['body']['messages'][-1]['role'] == 'tool'
    assert any(t['function']['name'] == 'web_search' for t in engine.requests[0]['body']['tools'])
    assert engine.requests[0]['body']['temperature'] == .2
    page.reload(); page.locator('.cfg').click()
    expect(page.locator('.profile-status')).to_have_text('Saved')
    page.get_by_role('button', name='Delete model profile', exact=True).click()
    page.get_by_role('alertdialog').get_by_role('button', name='Delete profile').click()
    expect(page.locator('.profile-select option')).to_have_count(1)
    assert arena.get('/api/profiles').json()['profiles'] == []


def test_add_stdio_mcp_in_settings_and_model_calls_discovered_tool(page, arena, engine):
    page.locator('#toolMenuToggle').click()
    page.get_by_role('menuitem', name='More tools').click()
    page.locator('#mcpAdd').click()
    page.get_by_role('menuitem', name='A program on this computer').click()
    dialog = page.get_by_role('dialog', name='Add a program')
    dialog.get_by_label('Name', exact=True).fill('UI runtime')
    python = os.environ.get('ARENA_TEST_PYTHON', sys.executable)
    fixture = str(Path(__file__).resolve().parent/'mcp_fixture.py')
    dialog.get_by_label('Command').fill(shlex.join([python, fixture, '--label', 'UI']))
    dialog.get_by_text('Advanced', exact=True).click()
    dialog.get_by_role('button', name='Add a value').click()
    dialog.get_by_label('Environment values, name').fill('PRIVATE_TOKEN')
    dialog.get_by_label('Environment values, value').fill('ui-secret')
    dialog.get_by_label('I trust this program').check()
    dialog.get_by_role('button', name='Start and add').click()
    card = page.locator('#mcpList').get_by_role('article', name='UI runtime')
    expect(card.locator('.status')).to_have_text('Ready')
    expect(card).to_contain_text('echo')
    assert 'ui-secret' not in json.dumps(arena.get('/api/config').json())
    go(page, 'chat')
    page.locator('#toolMenuToggle').click()
    page.locator('[data-tool="mcp:ui-runtime"]').click()
    page.keyboard.press('Escape')
    generate(page, 'MCP_TOOL use the echo tool'); finished(page)
    assert any(m.get('role')=='tool' and m['content']=='UI: from UI' for m in engine.requests[-1]['body']['messages'])
    assert engine.requests[-1]['body']['messages'][-1]['role']=='tool'


@pytest.mark.parametrize('width', [390, 1280])
def test_two_windows_keep_distinct_model_settings_and_tools_after_reload(page, arena, engine, width):
    page.set_viewport_size({'width':width,'height':900})
    compare_action(page, '#addPane')
    expect(page.locator('.pane')).to_have_count(2)
    records=[('fixture-model','Research',.2,64,11,True,True),
             ('fixture-vision','Chat',.8,96,22,False,False)]
    def select_window(index):
        if width<800:
            page.locator('#paneTabs [role=tab]').nth(index).click()
        return page.locator('.pane').nth(index)
    for index,(model,name,temp,budget,seed,think,web) in enumerate(records):
        pane=select_window(index)
        pane.locator('.model').select_option(model)
        pane.locator('.cfg').click()
        page.locator('.profile-name').fill(name)
        page.locator('.profile-default').check()
        page.locator('#param-temperature').fill(str(temp))
        page.locator('#param-max_tokens').fill(str(budget))
        page.locator('#param-seed').fill(str(seed))
        page.locator('#param-system').fill(name+' system prompt')
        page.locator('#param-level').evaluate('(el,value)=>{el.value=value;el.dispatchEvent(new Event("input",{bubbles:true}))}',1 if think else 0)
        page.locator('.profile-tools summary').click()
        page.locator('[data-pane-tool="web_search"]').set_checked(web)
        page.get_by_role('button',name='Save model profile',exact=True).click()
        expect(page.locator('.profile-status')).to_have_text('Saved')
        page.get_by_role('button',name='Close',exact=True).click()
    assert len(arena.get('/api/profiles').json()['profiles'])==2
    page.reload()
    expect(page.locator('.pane')).to_have_count(2)
    for index,(_,name,temp,*_) in enumerate(records):
        select_window(index).locator('.cfg').click()
        expect(page.locator('#param-temperature')).to_have_value(str(temp))
        expect(page.locator('.profile-name')).to_have_value(name)
        expect(page.locator('.profile-status')).to_have_text('Saved')
        page.get_by_role('button',name='Close',exact=True).click()
    generate(page,'Compare the independent settings in these windows')
    expect(page.locator('.msg.asst')).to_have_count(2)
    expect(page.locator('.dot.run')).to_have_count(0)
    assert len(engine.requests)==2
    for model,name,temp,budget,seed,think,web in records:
        request=next(x['body'] for x in engine.requests if x['body']['model']==model)
        assert request['temperature']==temp and request['max_tokens']==budget and request['seed']==seed
        assert request['chat_template_kwargs']['enable_thinking']==think
        assert request['messages'][0]['content'].endswith('\n'+name+' system prompt')
        assert ('Available tools: web_search' in request['messages'][0]['content']) is web
        assert bool(request.get('tools'))==web
    # Reset each conversation independently; saved defaults remain model-specific.
    for index,(_,_,temp,_,_,_,web) in enumerate(records):
        pane=select_window(index);pane.locator('.clr').click()
        page.get_by_role('alertdialog').get_by_role('button', name='Clear messages').click()
        expect(pane.locator('.msg')).to_have_count(0)
        pane.locator('.cfg').click()
        expect(page.locator('#param-temperature')).to_have_value(str(temp))
        page.locator('.profile-tools summary').click()
        if web:expect(page.locator('[data-pane-tool="web_search"]')).to_be_checked()
        else:expect(page.locator('[data-pane-tool="web_search"]')).not_to_be_checked()
        page.get_by_role('button',name='Close',exact=True).click()


def test_profile_with_thinking_then_a_person_who_uses_it(page, arena):
    page.goto(arena.url + '/?view=settings&section=profiles')
    page.locator('#openProfiles').click()
    form = page.get_by_role('dialog', name='New profile')
    choose_model(form, 'fixture-model')
    form.get_by_label('Profile name', exact=True).fill('Careful thinker')
    expect(form.get_by_label('Thinking limit in tokens')).to_be_hidden()
    form.get_by_label('Think before answering').check()
    form.get_by_label('Thinking limit in tokens').fill('512')
    form.get_by_role('button', name='Save profile', exact=True).click()
    expect(page.locator('#profileCards')).to_contain_text('Thinks first')
    saved = next(p for p in arena.get('/api/profiles').json()['profiles'] if p['name'] == 'Careful thinker')
    assert saved['engine'] == 'fixture' and saved['params'] == {'thinking': True, 'thinking_budget': 512}
    rid = arena.post('/api/rooms', {}).json()['id']
    page.goto(arena.url + '/?room=' + rid)
    page.locator('#roomStartAction').click()
    dialog = page.get_by_role('dialog', name='Add a person')
    dialog.get_by_role('combobox', name='Model').select_option(label='Careful thinker (fixture-model)')
    dialog.get_by_label('Name', exact=True).fill('Engineer 2')
    dialog.get_by_label('Role (optional)').fill('builder')
    dialog.get_by_role('button', name='Add person', exact=True).click()
    expect(page.locator('#roomMembers')).to_contain_text('@engineer-2')
    page.locator('#roomQuickAdd').click()
    dialog.get_by_label('Name', exact=True).fill('engineer 2')
    dialog.get_by_role('button', name='Add person', exact=True).click()
    expect(dialog.get_by_role('alert')).to_contain_text('already in this room')
    person, = arena.get('/api/rooms/' + rid).json()['participants']
    assert (person['profile_id'], person['role']) == (saved['id'], 'builder')


def test_send_while_profile_is_loading_preserves_the_prompt(page, arena, engine):
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model',
        'name': 'Research', 'params': {'temperature': .2}, 'tools': ['web_search'], 'default': True})
    assert profile.status_code == 201
    restore = []
    page.route('**/api/profiles', lambda route: restore.append(route))
    page.evaluate("localStorage.removeItem('tqa.ui.v2')")
    page.reload()
    page.locator('#prompt').fill('TOOL find sources while loading')
    page.locator('#prompt').press('Control+Enter')
    assert restore
    restore.pop().continue_()
    expect(page.locator('.msg.asst').first).not_to_be_empty(timeout=15000)
    finished(page)
    first = engine.requests[0]['body']
    assert first['temperature'] == .2
    assert any(t['function']['name'] == 'web_search' for t in first['tools'])
    assert first['messages'][-1]['content'] == 'TOOL find sources while loading'
