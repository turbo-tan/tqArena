"""Easy mode, documents: one way to add a file, plain-words status, no stale hint, honest Think label."""
import pytest

from test_modes_e2e import show_full_controls

from test_documents import MOCK_A, MOCK_B, MOCK_CHAT, SEPARATE, add_engines

pytestmark = [pytest.mark.e2e]


def test_easy_mode_document_flow(page, arena, tmp_path):
    add_engines(arena, MOCK_A, MOCK_B, MOCK_CHAT)
    assert arena.put('/api/documents/settings', {'embedding_engine_id': 'embed-a', 'compare_engine_id': 'embed-b',
                                                 'extraction_engine_id': 'chat'}).status_code == 200
    page.evaluate("localStorage.setItem('tqa.mode', 'easy')")
    page.reload()
    page.wait_for_function('() => document.body.classList.contains("easy")')
    pane = page.locator('.pane').first
    page.locator('#composerModel').click()
    page.get_by_role('menuitem', name='More models').click()
    page.locator('#modelPickerConnection').select_option('chat')
    page.locator('#modelPickerApply').click()
    assert page.locator('#toolMenuToggle').is_visible()
    assert not pane.locator('.model').is_visible()
    assert not page.locator('#groupStat').is_visible()
    source = tmp_path / 'desk-news.md'
    source.write_text(SEPARATE)
    page.locator('#toolMenuToggle').click()
    with page.expect_file_chooser() as chooser:
        page.locator('#toolMenu').locator('.attach-doc').click()
    chooser.value.set_files(str(source))
    chip = page.locator('#docChips .attachment')
    chip.locator('.doc-state', has_text='Ready').wait_for(timeout=30000)
    # the remove button is an icon with a name, not an icon plus a stray "x"
    assert chip.get_by_role('button', name='Remove desk-news.md from this chat').inner_text().strip() == ''
    pane.locator('.doc-card').wait_for()
    assert not pane.locator('.empty').is_visible()
    page.locator('#prompt').fill('What happened to interest rates?')
    page.locator('#send').click()
    cite = pane.locator('.msg.asst').last.locator('.doc-cite').first
    cite.wait_for(timeout=30000)
    # what adding a document does, and what the links in the answer are, is said on the page
    assert 'Answers use this document and link to the passages' in page.locator('#docChips').inner_text()
    assert cite.inner_text().isdigit() and 'desk-news.md' in cite.get_attribute('title')
    cite.click()
    page.locator('#passageDialog[open]').wait_for()
    page.locator('#passageClose').click()
    # Expert controls bring every control back
    show_full_controls(page)
    assert page.locator('#toolMenuToggle').is_visible() and pane.locator('.model').is_visible()
