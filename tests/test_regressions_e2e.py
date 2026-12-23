"""Failures observed in the review, exercised through actual HTTP streaming."""
from conftest import compare_action
import re
import time

import pytest
from playwright.sync_api import expect

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


def generate(page, prompt):
    page.locator('#prompt').fill(prompt)
    page.locator('#send').click()


def finished(page):
    expect(page.locator('.pane .dot.run')).to_have_count(0, timeout=15000)
    expect(page.locator('.msg.asst').first).not_to_be_empty()


def test_mobile_edit_keeps_composer_and_exit_visible(page):
    page.set_viewport_size({'width': 390, 'height': 844})
    generate(page, 'SVG square')
    finished(page)
    page.locator('.cbar button.html').first.click()
    page.locator('#mEdit').click()
    expect(page.locator('#prompt')).to_be_visible()
    finish = page.locator('#finishComposer')  # on a phone the chat is in front while you describe the change
    expect(finish).to_be_visible()
    expect(page.locator('#prompt')).to_be_in_viewport()
    finish.click()
    expect(finish).to_be_hidden()
    page.locator('#artifactPreview').click()
    expect(page.locator('#mEdit')).to_be_visible()


def test_new_chat_does_not_return_after_reload(page, arena):
    page.locator('[data-m="decode"]').first.click()
    generate(page, 'Persistent original message')
    finished(page)
    expect(page.locator('.msg.user')).to_contain_text('Persistent original message')
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        sessions = arena.get('/api/sessions').json()
        config = arena.get('/api/config').json()
        if sessions and (config.get('ui', {}).get('session') or page.evaluate('!!localStorage.getItem("tqa.ui.v2")')):
            break
        time.sleep(.05)
    assert sessions
    assert config.get('ui', {}).get('session') or page.evaluate('!!localStorage.getItem("tqa.ui.v2")')
    page.locator('.pane .clr').first.click()
    page.get_by_role('alertdialog').get_by_role('button', name='Clear messages').click()
    expect(page.locator('.msg.user')).to_have_count(0)
    page.reload()
    page.locator('.pane').first.wait_for()
    expect(page.locator('.msg.user')).to_have_count(0)


def test_adding_pane_during_stream_retains_active_response(page):
    generate(page, 'SLOW LONG retained stream')
    expect(page.locator('.msg.asst .md').first).to_contain_text('Line 0', timeout=10000)
    original = page.locator('.pane').first.get_attribute('data-pane-id')
    compare_action(page, '#addPane')
    if original:
        pane = page.locator(f'.pane[data-pane-id="{original}"]')
    else:
        pane = page.locator('.pane').first
    expect(pane.locator('.msg.asst')).to_contain_text('Line 0', timeout=4000)
    page.locator('#stop').click()


def test_stopping_stream_persists_partial_output(page, arena):
    generate(page, 'SLOW LONG cancellation')
    expect(page.locator('.msg.asst .md').first).to_contain_text('Line 0', timeout=10000)
    page.locator('#stop').click()
    deadline = time.monotonic() + 5
    runs = []
    while time.monotonic() < deadline:
        runs = arena.get('/api/runs').json()
        if runs:
            break
        time.sleep(.05)
    assert runs, 'Cancellation must persist a terminal run'
    assert 'Line 0' in runs[0]['content']
    assert runs[0].get('status') in ('stopped', 'interrupted')
    page.reload()
    expect(page.locator('.msg.asst').first).to_contain_text('Line 0', timeout=10000)
