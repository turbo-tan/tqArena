"""Changes in the project folder in the browser: look at a file, undo, put back, commit."""
import pytest
from playwright.sync_api import expect

from test_changes import new_repository, sh
from test_chat_scope_e2e import choose_folder, plus

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


@pytest.fixture(autouse=True)
def repo(browser, tmp_path, monkeypatch):
    return new_repository(tmp_path / 'home' / 'project', monkeypatch)


def open_changes(page, repo):
    choose_folder(page, repo, 'readonly')
    plus(page).locator('.folder-changes').click()
    return page.locator('#folderChanges')


def test_look_undo_put_back_and_commit(page, repo):
    broken = []
    page.on('pageerror', lambda error: broken.append(str(error)))
    (repo / 'new file.txt').write_text('<img src=x onerror="window.broken=1">\n')
    box = open_changes(page, repo)
    expect(box.locator('.change')).to_have_count(4)
    box.locator('.change-file', has_text='a.txt').click()
    expect(box.locator('.change-text .add')).to_have_text('+2')
    expect(box.locator('.change-text .del')).to_have_text('-two')
    box.locator('.change-file', has_text='new file.txt').click()
    expect(box.locator('.change-text .add')).to_have_count(2)
    assert page.evaluate('window.broken') is None
    for name in ('gone.txt', 'new file.txt', 'sub/b.txt'):
        box.get_by_role('checkbox', name='Choose ' + name).uncheck()
    box.get_by_role('button', name='Undo 1 file').click()
    page.get_by_role('alertdialog').get_by_role('button', name='Undo').click()
    expect(box.locator('.change')).to_have_count(3)
    assert (repo / 'a.txt').read_text() == 'one\ntwo\n'
    box.get_by_role('button', name='Put back').click()
    expect(box.locator('.change')).to_have_count(4)
    expect(box.get_by_role('button', name='Commit 1 file')).to_be_enabled()
    box.get_by_label('Message').fill('Second')
    box.get_by_label('New branch (optional)').fill('try')
    box.get_by_role('button', name='Commit 1 file').click()
    expect(box.locator('.change')).to_have_count(3)
    expect(box).to_contain_text('Branch try, 1 ahead of main')
    assert sh(repo, 'git', 'show', '--format=%s', '--name-only').split() == ['Second', 'a.txt']
    box.get_by_label('Compare with').select_option('branch')
    expect(box.locator('.change')).to_have_count(4)
    expect(box.get_by_role('checkbox')).to_have_count(0)
    expect(box.get_by_role('button', name='Open a pull request')).to_have_count(0)  # there is no GitHub address
    assert broken == []


@pytest.mark.parametrize('width', [390, 1280])
def test_the_dialog_fits_the_screen(page, repo, width):
    (repo / 'a.txt').write_text('long ' * 200)
    page.set_viewport_size({'width': width, 'height': 844})
    box = open_changes(page, repo)
    box.locator('.change-file').first.click()
    box.locator('.change-text').first.wait_for()
    place = box.bounding_box()
    assert place['x'] >= 0 and place['x'] + place['width'] <= width
    assert page.evaluate("(d => d.scrollWidth - d.clientWidth)(document.querySelector('#folderChanges'))") <= 0
