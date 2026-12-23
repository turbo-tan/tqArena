"""Add-ins, tool servers: approval before a program starts, use in a chat, off, on, change, remove. The program is real."""
import os
from pathlib import Path
import shlex
import sys

import httpx
import pytest
from playwright.sync_api import expect

from conftest import go
from test_profiles_e2e import finished, generate

pytestmark = [pytest.mark.e2e, pytest.mark.critical]

FIXTURE = str(Path(__file__).resolve().parent / 'mcp_fixture.py')


def running(label):
    """Process ids of the programs that were started with this label in their command."""
    found = []
    for entry in Path('/proc').iterdir():
        if entry.name.isdigit():
            try:
                parts = (entry / 'cmdline').read_bytes().split(b'\0')
            except OSError:
                continue
            if label.encode() in parts:
                found.append(int(entry.name))
    return found


def wait_ended(page, label):
    for _ in range(50):
        if not running(label):
            return
        page.wait_for_timeout(100)
    pytest.fail(f'{label} still runs')


def add(page, name, command):
    page.locator('#mcpAdd').click()
    page.get_by_role('menuitem', name='A program on this computer').click()
    dialog = page.get_by_role('dialog', name='Add a program')
    dialog.get_by_label('Name', exact=True).fill(name)
    dialog.get_by_label('Command').fill(command)
    return dialog


def card_of(page, name):
    return page.locator('#mcpList').get_by_role('article', name=name)


def servers(arena):
    return arena.get('/api/config').json().get('mcp_servers') or []


def test_the_whole_life_of_a_program(page, arena, engine, tmp_path):
    label = 'life-' + tmp_path.name
    command = shlex.join([os.environ.get('ARENA_TEST_PYTHON', sys.executable), FIXTURE, '--label', label])
    go(page, 'addins')
    expect(page.locator('#mcpNone')).to_be_visible()
    dialog = add(page, 'Echo tools', command)
    # Nothing starts and nothing is saved without the tick, and the exact command is shown.
    expect(dialog.locator('.command-parts code')).to_have_text(shlex.split(command))
    dialog.get_by_role('button', name='Start and add').click()
    expect(dialog.get_by_role('alert')).to_contain_text('I trust this program')
    assert servers(arena) == [] and running(label) == []
    # A tick stands for one command: a change takes it back.
    dialog.get_by_label('I trust this program').check()
    dialog.get_by_label('Command').fill(command + ' ')
    expect(dialog.get_by_label('I trust this program')).to_be_checked()
    dialog.get_by_label('Command').fill(command + ' more')
    expect(dialog.get_by_label('I trust this program')).not_to_be_checked()
    dialog.get_by_label('Command').fill(command)
    dialog.get_by_label('I trust this program').check()
    dialog.get_by_role('button', name='Start and add').click()

    card = card_of(page, 'Echo tools')
    expect(card.locator('.status')).to_have_text('Ready')
    expect(card).to_contain_text('2 tools: echo, fail')
    assert len(running(label)) == 1
    card.get_by_role('button', name='Test').click()
    expect(card.locator('.stat')).to_have_text('Works: 2 tools.')
    go(page, 'chat')
    page.locator('#toolMenuToggle').click()
    page.locator('#toolMenu').get_by_role('menuitemcheckbox', name='Echo tools').click()
    page.keyboard.press('Escape')
    expect(page.locator('#toolChips')).to_contain_text('Echo tools')
    generate(page, 'MCP_TOOL use the echo tool')
    finished(page)
    assert any(m.get('role') == 'tool' and m['content'] == label + ': from UI' for m in engine.requests[-1]['body']['messages'])

    go(page, 'addins')
    card.get_by_role('switch').uncheck()
    expect(card.locator('.status')).to_have_text('Off')
    wait_ended(page, label)
    assert servers(arena)[0]['enabled'] is False
    page.reload()
    expect(card.locator('.status')).to_have_text('Off')
    card.get_by_role('switch').check()
    expect(card.locator('.status')).to_have_text('Ready')
    assert len(running(label)) == 1

    card.get_by_role('button', name='More for Echo tools').click()
    page.get_by_role('menuitem', name='Remove').click()
    page.get_by_role('alertdialog', name='Remove Echo tools?').get_by_role('button', name='Cancel').click()
    expect(card).to_be_visible()
    card.get_by_role('button', name='More for Echo tools').click()
    page.get_by_role('menuitem', name='Remove').click()
    page.get_by_role('alertdialog', name='Remove Echo tools?').get_by_role('button', name='Remove').click()
    expect(card).to_have_count(0)
    wait_ended(page, label)
    page.reload()
    expect(page.locator('#mcpNone')).to_be_visible()
    assert servers(arena) == []
    go(page, 'chat')
    expect(page.locator('#toolChips')).not_to_contain_text('Echo tools')


def test_a_changed_command_asks_again_and_other_changes_do_not(page, arena, tmp_path):
    label = 'edit-' + tmp_path.name
    command = shlex.join([os.environ.get('ARENA_TEST_PYTHON', sys.executable), FIXTURE, '--label', label])
    assert arena.put('/api/config', {**arena.get('/api/config').json(), 'mcp_servers': [
        {'id': 'first', 'transport': 'stdio', 'command': shlex.split(command)[0], 'args': shlex.split(command)[1:], 'enabled': True, 'env': {'PRIVATE_TOKEN': 'kept-secret'}},
        {'id': 'second', 'transport': 'http', 'url': 'http://127.0.0.1:9/mcp', 'enabled': False}]}).status_code == 200
    page.reload()
    go(page, 'addins')
    card = card_of(page, 'first')
    expect(card.locator('.status')).to_have_text('Ready')

    def edit():
        card.get_by_role('button', name='More for').click()
        page.get_by_role('menuitem', name='Edit').click()
        return page.get_by_role('dialog', name='Edit ')
    dialog = edit()
    dialog.get_by_label('Name', exact=True).fill('Echo again')
    expect(dialog.get_by_label('I trust this program')).to_be_hidden()
    dialog.get_by_role('button', name='Save').click()
    card = card_of(page, 'Echo again')
    expect(card.locator('.status')).to_have_text('Ready')
    dialog = edit()
    dialog.get_by_label('Command').fill(command + '-new')
    dialog.get_by_role('button', name='Start and save').click()
    expect(dialog.get_by_role('alert')).to_contain_text('I trust this program')
    assert running(label + '-new') == [] and len(running(label)) == 1
    dialog.get_by_label('I trust this program').check()
    dialog.get_by_role('button', name='Start and save').click()
    expect(card.locator('.status')).to_have_text('Ready')
    wait_ended(page, label)
    assert len(running(label + '-new')) == 1
    # A change to another card leaves the saved secret where it is; it is never sent to the page.
    card_of(page, 'second').get_by_role('button', name='More for').click()
    page.get_by_role('menuitem', name='Remove').click()
    page.get_by_role('alertdialog').get_by_role('button', name='Remove').click()
    expect(card_of(page, 'second')).to_have_count(0)
    saved = servers(arena)
    assert [s['id'] for s in saved] == ['first'] and saved[0]['env_configured'] == ['PRIVATE_TOKEN']
    assert 'kept-secret' not in arena.get('/api/config').text


def test_a_program_that_does_not_start_says_why_and_can_be_tried_again(page, arena, tmp_path):
    missing = tmp_path / 'tool.py'
    go(page, 'addins')
    dialog = add(page, 'Later', shlex.join([os.environ.get('ARENA_TEST_PYTHON', sys.executable), str(missing), '--label', 'late']))
    dialog.get_by_label('I trust this program').check()
    dialog.get_by_role('button', name='Start and add').click()
    card = card_of(page, 'Later')
    expect(card.locator('.status')).to_have_text('Not reachable', timeout=40000)
    expect(card.get_by_role('alert')).to_contain_text('Later did not start')
    missing.write_text(Path(FIXTURE).read_text())
    card.get_by_role('button', name='Try again').click()
    expect(card.locator('.status')).to_have_text('Ready', timeout=40000)

    dialog = add(page, 'No such command', '/no/such/program --x')
    dialog.get_by_label('I trust this program').check()
    dialog.get_by_role('button', name='Start and add').click()
    expect(card_of(page, 'No such command').get_by_role('alert')).to_contain_text('/no/such/program', timeout=40000)


def test_web_address_and_pasted_setup_fill_the_right_form(page, arena):
    go(page, 'addins')
    page.locator('#mcpAdd').click()
    page.get_by_role('menuitem', name='A web address').click()
    dialog = page.get_by_role('dialog', name='Add a web address')
    expect(dialog.get_by_label('Command')).to_have_count(0)
    dialog.get_by_role('button', name='Add', exact=True).click()
    expect(dialog.get_by_role('alert')).to_have_text('Enter a name first.')
    dialog.get_by_text('Advanced', exact=True).click()
    dialog.get_by_label('Setup from another app (JSON)').fill('{"mcpServers": {"notes": {"command": "npx", "args": ["-y", "my tool"]}}}')
    dialog = page.get_by_role('dialog', name='Add a program')
    expect(dialog.get_by_label('Command')).to_have_value('npx -y "my tool"')
    expect(dialog.get_by_label('I trust this program')).not_to_be_checked()
    dialog.get_by_role('button', name='Cancel').click()
    assert servers(arena) == []


def test_examples_are_offered_and_need_the_same_permission(page, arena):
    examples = arena.get('/api/tools/examples').json()['examples']
    assert [Path(item['args'][0]).name for item in examples] == ['text_tools.py', 'host_diag.py']
    go(page, 'addins')
    page.locator('#mcpAdd').click()
    page.get_by_role('menuitem', name='Try the text tools example').click()
    dialog = page.get_by_role('dialog', name='Add a program')
    expect(dialog.get_by_label('Name', exact=True)).to_have_value('Text tools')
    expect(dialog.get_by_label('I trust this program')).not_to_be_checked()


def test_search_shows_only_what_fits(page):
    go(page, 'addins')
    page.locator('#addinsSearch').fill('picture')
    expect(page.locator('#addinTools').get_by_role('article', name='Pictures')).to_be_visible()
    expect(page.locator('#addinTools').get_by_role('article', name='Web search')).to_be_hidden()
    page.locator('#addinsSearch').fill('zzz')
    expect(page.locator('#addinsNothing')).to_be_visible()


def test_a_member_has_no_add_ins_page_and_the_server_refuses(page, arena, tmp_path):
    password = 'add-ins member test password'
    with httpx.Client(base_url=arena.url, timeout=30, trust_env=False) as owner, httpx.Client(base_url=arena.url, timeout=30, trust_env=False) as member:
        owner.headers['X-Arena-CSRF'] = owner.post('/api/auth/setup', json={'username': 'owner', 'password': password}).json()['csrf']
        config = owner.get('/api/config').json()
        config['mcp_servers'] = [{'id': key, 'name': key.title(), 'transport': 'stdio', 'enabled': True, 'command': os.environ.get('ARENA_TEST_PYTHON', sys.executable),
                                  'args': [FIXTURE, '--label', key + tmp_path.name]} for key in ('echo', 'private')]
        assert owner.put('/api/config', json=config).status_code == 200
        made = owner.post('/api/team/users', json={'username': 'alice', 'password': password, 'engine_ids': ['fixture'], 'profile_ids': [], 'tool_ids': ['mcp:echo'], 'max_tokens': 64})
        assert made.status_code == 201, made.text
        member.headers['X-Arena-CSRF'] = member.post('/api/auth/login', json={'username': 'alice', 'password': password}).json()['csrf']
        for call in (member.get('/api/tools/examples'), member.post('/api/tools/echo/restart', json={}), member.put('/api/config', json={'mcp_servers': []})):
            assert call.status_code == 403, call.url
        # Only the tool that was given to this account is named, and no command.
        assert member.get('/api/tools').json()['mcp'] == {'echo': {'ok': True}}
        assert member.get('/api/config').json()['mcp_servers'] == [{'id': 'echo', 'name': 'Echo', 'enabled': True}]
        page.context.add_cookies([{'name': 'arena_session', 'value': member.cookies['arena_session'], 'url': arena.url}])
        page.goto(arena.url + '/?view=addins')
        expect(page.locator('.pane').first).to_be_visible()
        expect(page.locator('#chatSidebar [data-place="addins"]')).to_be_hidden()
        expect(page.locator('#addinsHome')).to_be_hidden()
        page.locator('#toolMenuToggle').click()
        expect(page.get_by_role('menuitemcheckbox', name='Echo')).to_contain_text('Ready')
