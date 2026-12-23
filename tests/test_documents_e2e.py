"""Documents in the main chat: paperclip, processing chip, Document card, cited answer, compare card, new chat."""
import re

import pytest
from playwright.sync_api import expect

from conftest import compare_action, go

from test_documents import MOCK_A, MOCK_B, MOCK_CHAT, SEPARATE, add_engines

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


def test_document_in_the_chat(page, arena, tmp_path):
    add_engines(arena, MOCK_A, MOCK_B, MOCK_CHAT, {'id': 'cloud', 'name': 'Cloud model', 'kind': 'openai-api',
                                                  'base_url': arena.engine.url, 'model': 'fixture-model'})
    assert arena.put('/api/documents/settings', {'embedding_engine_id': 'embed-a', 'compare_engine_id': 'embed-b',
                                                 'extraction_engine_id': 'chat'}).status_code == 200
    page.reload()
    page.wait_for_function('() => window.arenaEngineRoles && window.arenaEngineRoles["embed-a"] === "embedding"')
    pane = page.locator('.pane').first
    assert 'Mock embedder A' not in ' '.join(pane.locator('.eng option').all_inner_texts())
    pane.locator('.eng').select_option('chat')
    source = tmp_path / 'desk-news.md'
    source.write_text(SEPARATE)
    with page.expect_file_chooser() as chooser:
        page.locator('#toolMenuToggle').click()
        page.locator('#toolMenu .attach-doc').click()
    chooser.value.set_files(str(source))
    chip = page.locator('#docChips .attachment')
    chip.locator('.doc-state', has_text='Ready').wait_for(timeout=30000)
    expect(page.locator('dialog[open]')).to_have_count(0)
    card = pane.locator('.doc-card')
    card.locator('summary').click()
    assert 'desk-news.md' in card.inner_text() and 'earnings 1' in card.inner_text()
    page.locator('#prompt').fill('What happened to interest rates?')
    page.locator('#send').click()
    answer = pane.locator('.msg.asst').last
    answer.locator('.doc-cite').first.wait_for(timeout=30000)
    turn = pane.locator('.doc-turn')
    assert 'whole document' in turn.locator('summary').inner_text() and turn.locator('.doc-rank > div').count() == 2
    answer.locator('.doc-cite').first.click()
    page.locator('#passageDialog[open]').wait_for()
    assert 'desk-news.md' in page.locator('#passageTitle').inner_text()
    page.locator('#passageClose').click()
    page.reload()
    page.locator('#docChips .attachment').wait_for()
    pane = page.locator('.pane').first
    pane.locator('.doc-card').wait_for()
    pane.locator('.msg.asst .doc-cite').first.wait_for()
    sid = page.evaluate('sessionId')
    page.evaluate("localStorage.removeItem('tqa.ui.v2')")
    page.reload()
    page.evaluate('id => openSession(id)', sid)
    page.locator('#docChips .attachment .doc-state', has_text='Ready').wait_for()
    compare_action(page, 'button[data-n="2"][aria-label="2 windows"]')
    second = page.locator('.pane').nth(1)
    second.locator('.eng').select_option('cloud')
    page.locator('#prompt').fill('Summarise the document')
    page.locator('#send').click()
    second.locator('.doc-blocked').wait_for(timeout=30000)
    assert 'answers without the document' in second.locator('.doc-blocked').inner_text()
    first = page.locator('.pane').first
    first.locator('.doc-turn').nth(1).wait_for(timeout=30000)
    first.locator('.msg.asst').last.locator('.doc-cite').first.wait_for(timeout=30000)
    page.evaluate('startNewSession()')
    page.wait_for_function('() => !document.querySelector("#docChips .attachment") && !document.querySelector(".pane .doc-card")')
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


def test_paste_text_in_the_library(page, arena):
    add_engines(arena, MOCK_A, MOCK_B, MOCK_CHAT)
    assert arena.put('/api/documents/settings', {'embedding_engine_id': 'embed-a', 'extraction_engine_id': 'chat',
                                                 'profile': 'general'}).status_code == 200
    page.reload()
    page.wait_for_function('() => window.arenaEngineRoles && window.arenaEngineRoles["embed-a"] === "embedding"')
    go(page, 'library')
    page.get_by_role('button', name='Add a document').click()
    dialog = page.get_by_role('dialog', name='Add a document')
    dialog.get_by_role('button', name='Add', exact=True).click()
    expect(dialog.get_by_role('alert')).to_have_text('Choose a file or paste some text first.')
    dialog.get_by_text('Paste text instead').click()
    dialog.get_by_label('Title').fill('2 Corinthians 4')
    dialog.get_by_label('Text', exact=True).fill('4 Therefore we do not lose heart.\n\n7 We have this treasure in jars of clay.')
    dialog.get_by_role('button', name='Add', exact=True).click()
    expect(page.locator('#docChips .attachment .doc-state')).to_have_text('Ready', timeout=30000)  # in the chat behind this page
    item = page.locator('#libraryPanel').get_by_role('article', name='2 Corinthians 4.txt')
    expect(item).to_contain_text('in the open chat')
    doc = arena.get('/api/documents').json()['documents'][0]
    assert doc['name'] == '2 Corinthians 4.txt' and doc['passages'] >= 1
    item.get_by_role('button', name=re.compile('^2 Corinthians 4.txt')).click()  # its passages
    expect(page.locator('#documentPassages')).to_contain_text('treasure in jars of clay')
    page.get_by_role('button', name='All documents').click()
    item.get_by_role('button', name='Ask about it').click()
    page.locator('.pane .eng').first.select_option('chat')
    page.locator('#prompt').fill('What do we have in jars of clay?')
    page.locator('#send').click()
    cite = page.locator('.msg.asst .doc-cite').first
    cite.wait_for(timeout=30000)
    cite.click()
    expect(page.locator('#passageBody')).to_contain_text('lose heart')
    page.locator('#passageClose').click()
    go(page, 'library')
    item.get_by_role('button', name='More for 2 Corinthians 4.txt').click()
    page.get_by_role('menuitem', name='Delete').click()
    page.get_by_role('alertdialog').get_by_role('button', name='Delete document').click()
    expect(item).to_have_count(0)
    assert arena.get('/api/documents').json()['documents'] == []
    go(page, 'chat')
    expect(page.locator('#docChips .attachment')).to_have_count(0)


def test_document_without_a_search_model_is_ready_and_not_an_error(page, arena):
    add_engines(arena, MOCK_CHAT)
    assert arena.put('/api/documents/settings', {'extraction_engine_id': 'chat'}).status_code == 200
    page.goto(arena.url)
    page.locator('#docClipInput').set_input_files({'name': 'fern.md', 'mimeType': 'text/markdown', 'buffer': b'# Ferns\n\nWater a fern once a week in winter.'})
    chip = page.locator('#docChips .attachment')
    chip.locator('.doc-state', has_text='Ready').wait_for(timeout=30000)
    assert 'warn' not in chip.get_attribute('class').split()
    expect(page.locator('#notice')).to_have_text('fern.md is ready. Ask about it in the chat.')
    card = page.locator('.doc-card').first
    card.locator('summary').click()
    assert '1 passage' in card.inner_text() and '1 passages' not in card.inner_text()
    assert 'Searched by words' in card.inner_text() and card.locator('.field-error').count() == 0
