"""Session history in the browser: from the project folder to a chat that goes on with one."""
import pytest
from playwright.sync_api import expect

from test_agent_sessions import lines
from test_chat_scope_e2e import READ, ask, choose_folder, folder_menu, offered, plus

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


@pytest.fixture(autouse=True)
def project(browser, tmp_path, monkeypatch):
    """The server of the test gets a home folder of its own, so it never sees the sessions of the person who runs the test."""
    folder = tmp_path / 'home' / 'project'
    folder.mkdir(parents=True)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    for number in range(34):
        say = lambda role, text: {'type': role, 'cwd': str(folder), 'message': {'role': role, 'content': text}}
        lines(tmp_path / f'home/.claude/projects/p/old-{number}.jsonl', say('user', f'Task {number}'), say('assistant', f'**Done** with {number} <img src=x onerror="window.broken=1">'))
    return folder


def test_find_read_and_continue_an_old_session(page, engine, project):
    expect(page.locator('#projectFolder')).to_be_hidden()
    choose_folder(page, project, 'edit')
    folder_menu(page, 'Session history')
    box = page.locator('#oldSessions')
    expect(box.locator('.session-row')).to_have_count(30)
    box.get_by_role('button', name='Show older (4 more)').click()
    expect(box.locator('.session-row')).to_have_count(34)
    box.get_by_role('searchbox').fill('task 17')
    expect(box.locator('.session-row')).to_have_count(1)
    box.locator('.session-row').click()
    expect(box.locator('article')).to_have_count(2)
    expect(box.locator('article.assistant strong')).to_have_text('Done')
    assert page.evaluate('window.broken') is None
    expect(box.get_by_role('button', name='Copy command for Claude Code')).to_have_attribute('title', f'cd {project} && claude --resume old-17')
    box.get_by_role('button', name='All sessions').click()
    expect(box.get_by_role('searchbox')).to_have_value('task 17')
    box.locator('.session-row').click()
    box.get_by_role('button', name='Restore session').click()
    expect(box).to_have_count(0)
    expect(page.locator('.msg')).to_have_count(2)
    expect(page.locator('#projectFolder')).to_contain_text('project (read only)')
    ask(page, 'What did we do last?')
    sent = [m['content'] for m in engine.requests[-1]['body']['messages'] if m['role'] != 'system']
    assert sent[0] == 'Task 17' and sent[-1] == 'What did we do last?' and offered(engine) == READ


@pytest.mark.parametrize('width', [390, 1280])
def test_the_dialog_fits_the_screen(page, project, width):
    choose_folder(page, project, 'readonly')
    page.set_viewport_size({'width': width, 'height': 844})
    folder_menu(page, 'Session history')
    page.locator('#oldSessions .session-row').first.click()
    page.locator('#oldSessions article').first.wait_for()
    dialog = page.get_by_role('dialog', name='Session history')
    expect(dialog.get_by_role('button', name='Restore session')).to_be_in_viewport()
    expect(dialog).to_contain_text('Restore session starts a new chat with the first request and the end of this session.')
    box = page.locator('#oldSessions').bounding_box()
    assert box['x'] >= 0 and box['x'] + box['width'] <= width
    assert page.evaluate("(d => d.scrollWidth - d.clientWidth)(document.querySelector('#oldSessions'))") <= 0


def test_a_slow_disk_shows_that_it_is_working(page, project):
    broken = []
    page.on('pageerror', lambda error: broken.append(str(error)))
    choose_folder(page, project, 'readonly')
    held, free = [], []  # the answers wait until the page was seen waiting
    page.route('**/api/agent-sessions?*', lambda route: route.continue_() if free else held.append(route))
    folder_menu(page, 'Session history')
    expect(page.locator('#oldSessions .skeleton')).to_be_visible()
    free.append(True)
    for route in held:
        route.continue_()
    expect(page.locator('#oldSessions .session-row')).to_have_count(30)
    expect(page.locator('#oldSessions .skeleton')).to_have_count(0)
    assert broken == []


def test_the_folder_dialog_offers_the_newest_sessions(page, project):
    plus(page).locator('.attach-workspace').click()
    picker = page.locator('#workspacePicker')
    page.locator('#wsPathInput').fill('/nowhere')
    expect(page.locator('#wsPresetSelect')).to_have_value('')
    expect(page.locator('#wsSessions')).to_be_hidden()
    page.locator('#wsPathInput').fill(str(project))
    expect(picker.locator('.session-row')).to_have_count(3)
    expect(picker.locator('#wsSessions [data-icon=history]')).to_have_text('Session history of this folder')
    title = picker.locator('.session-row b').first.inner_text()
    picker.locator('.session-row').first.click()
    expect(picker).to_be_hidden()
    box = page.locator('#oldSessions')
    expect(box.locator('h3')).to_have_text(title)
    box.get_by_role('button', name='All sessions').click()
    expect(box.locator('.session-row')).to_have_count(30)
    box.get_by_role('button', name='Close').click()
    plus(page).locator('.attach-workspace').click()
    page.locator('#wsPathInput').fill(str(project))
    picker.get_by_role('button', name='Show all 34').click()
    expect(box.locator('.session-row')).to_have_count(30)
