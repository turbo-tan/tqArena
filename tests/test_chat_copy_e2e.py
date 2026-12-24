"""The working copy of a chat in the browser: make it, bring its work back, remove it."""
import pytest
from playwright.sync_api import expect

from test_changes import new_repository, sh
from test_chat_scope_e2e import choose_folder, plus

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


@pytest.fixture(autouse=True)
def repo(browser, tmp_path, monkeypatch):
    return new_repository(tmp_path / 'home' / 'project', monkeypatch)


def open_copy(page):
    plus(page).locator('.chat-copy').click()
    return page.locator('#chatCopy')


def test_make_bring_back_and_remove(page, repo):
    broken = []
    page.on('pageerror', lambda error: broken.append(str(error)))
    choose_folder(page, repo, 'edit')
    box = open_copy(page)
    expect(box).to_contain_text('4 files in your folder are not committed')
    box.get_by_role('button', name='Make a copy').click()
    expect(box).to_contain_text('This chat works in its own copy, on branch chat/new-chat')
    expect(page.locator('#workspaceChips')).to_contain_text('new-chat')
    expect(box.get_by_role('button', name='Bring back into main')).to_be_disabled()
    copy = repo / '.tqarena/copies/new-chat'
    (copy / 'made.txt').write_text('new\n')
    box.get_by_role('button', name='Changes').click()
    changes = page.locator('#folderChanges')
    changes.get_by_label('Message').fill('Made')
    changes.get_by_role('button', name='Commit 1 file').click()
    expect(changes).to_contain_text('Everything is committed.')
    changes.get_by_role('button', name='Close').click()
    box = open_copy(page)
    box.get_by_role('button', name='Bring back into main').click()
    expect(box).to_contain_text('0 commits not in main yet')
    assert (repo / 'made.txt').read_text() == 'new\n'
    box.get_by_role('button', name='Remove the copy').click()
    page.get_by_role('alertdialog').get_by_role('button', name='Remove').click()
    expect(box.get_by_role('button', name='Make a copy')).to_be_visible()
    expect(page.locator('#workspaceChips')).to_contain_text('project')
    assert not copy.exists() and sh(repo, 'git', 'branch', '--list', 'chat/*') == ''
    assert broken == []


@pytest.mark.parametrize('width', [390, 1280])
def test_another_chat_can_go_on_in_a_copy(page, repo, width):
    from tq_arena import chat_copy
    chat_copy.make(repo, 'A very long name of a chat about many things')
    page.set_viewport_size({'width': width, 'height': 844})
    choose_folder(page, repo, 'readonly')
    box = open_copy(page)
    expect(box).to_contain_text('Other copies of this project')
    assert box.evaluate('b => b.scrollWidth <= b.clientWidth')
    box.get_by_role('button', name='Work in it').click()
    expect(box).to_contain_text('This chat works in its own copy')
