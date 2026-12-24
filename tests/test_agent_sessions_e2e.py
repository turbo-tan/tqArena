"""Old sessions in the browser: from the project folder to a chat that goes on with one."""
import pytest
from playwright.sync_api import expect

from test_agent_sessions import lines
from test_chat_scope_e2e import READ, ask, choose_folder, offered, plus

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
    expect(plus(page).locator('.old-sessions')).to_have_count(0)  # there is no folder yet
    page.keyboard.press('Escape')
    choose_folder(page, project, 'edit')
    plus(page).locator('.old-sessions').click()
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
    box.get_by_role('button', name='Continue here').click()
    expect(box).to_have_count(0)
    expect(page.locator('.msg')).to_have_count(2)
    expect(page.locator('#workspaceChips')).to_contain_text('project (read only)')
    ask(page, 'What did we do last?')
    sent = [m['content'] for m in engine.requests[-1]['body']['messages'] if m['role'] != 'system']
    assert sent[0] == 'Task 17' and sent[-1] == 'What did we do last?' and offered(engine) == READ


@pytest.mark.parametrize('width', [390, 1280])
def test_the_dialog_fits_the_screen(page, project, width):
    choose_folder(page, project, 'readonly')
    page.set_viewport_size({'width': width, 'height': 844})
    plus(page).locator('.old-sessions').click()
    page.locator('#oldSessions .session-row').first.click()
    page.locator('#oldSessions article').first.wait_for()
    box = page.locator('#oldSessions').bounding_box()
    assert box['x'] >= 0 and box['x'] + box['width'] <= width
    assert page.evaluate("(d => d.scrollWidth - d.clientWidth)(document.querySelector('#oldSessions'))") <= 0


def test_a_slow_disk_shows_that_it_is_working(page, project):
    broken = []
    page.on('pageerror', lambda error: broken.append(str(error)))
    choose_folder(page, project, 'readonly')
    page.route('**/api/agent-sessions?*', lambda route: (page.wait_for_timeout(900), route.continue_()))
    plus(page).locator('.old-sessions').click()
    expect(page.locator('#oldSessions .skeleton')).to_be_visible()
    expect(page.locator('#oldSessions .session-row')).to_have_count(30)
    expect(page.locator('#oldSessions .skeleton')).to_have_count(0)
    assert broken == []
