"""Connection recovery uses real browser network failures and explicit resends."""
import pytest
from playwright.sync_api import expect

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


@pytest.mark.parametrize('width', [390, 1280])
@pytest.mark.parametrize('reload', [False, True])
def test_disconnected_send_restores_draft_without_polluting_retry(page, arena, engine, width, reload):
    page.set_viewport_size({'width': width, 'height': 900})
    expect(page.locator('.model').first).to_be_enabled()
    prompt = 'Keep my connection recovery draft'
    page.locator('#fileInput').set_input_files({
        'name': 'recovery.txt', 'mimeType': 'text/plain', 'buffer': b'Recovery attachment',
    })
    expect(page.locator('#attachments')).to_contain_text('recovery.txt')
    page.locator('#prompt').fill(prompt)
    arena.stop()
    try:
        page.locator('#send').click()
        expect(page.locator('#notice')).to_contain_text('draft')
        expect(page.locator('#prompt')).to_have_value(prompt)
        expect(page.locator('#attachments')).to_contain_text('recovery.txt')
        assert engine.requests == []
        assert page.evaluate('panes[0].history.length') == 0
        expect(page.locator('.msg.user, .msg.asst')).to_have_count(0)
    finally:
        arena.start()
    if reload:
        page.reload()
    expect(page.locator('#prompt')).to_have_value(prompt)
    expect(page.locator('#attachments')).to_contain_text('recovery.txt')
    assert engine.requests == []
    page.locator('#send').click()
    expect(page.locator('.msg.asst').last).to_contain_text(prompt)
    expect(page.locator('.pane .dot.run')).to_have_count(0)
    assert len(engine.requests) == 1
    sent = engine.requests[0]['body']['messages']
    users = [m for m in sent if m['role'] == 'user']
    assert len(users) == 1
    assert users[0]['content'] == [
        {'type': 'text', 'text': prompt},
        {'type': 'text', 'text': '\nAttachment: recovery.txt\nRecovery attachment'},
    ]
    session = arena.get('/api/sessions/' + arena.get('/api/sessions').json()[0]['id']).json()
    assert len(session['panes'][0]['history']) == 2


def test_connection_failure_does_not_replace_a_newer_draft(page, arena, engine):
    expect(page.locator('.model').first).to_be_enabled()
    page.locator('#prompt').fill('Original disconnected request')
    arena.stop()
    try:
        page.evaluate('''async () => {
            const attempt = sendAll();
            await Promise.resolve();
            document.querySelector('#prompt').value = 'My next draft';
            document.querySelector('#prompt').dispatchEvent(new Event('input', {bubbles: true}));
            await attempt;
        }''')
        expect(page.locator('#prompt')).to_have_value('My next draft')
        assert page.evaluate('panes[0].history.length') == 0
        assert engine.requests == []
    finally:
        arena.start()
    page.reload()
    expect(page.locator('#prompt')).to_have_value('My next draft')


def test_midstream_disconnect_preserves_reply_and_never_resubmits(page, arena, engine):
    expect(page.locator('.model').first).to_be_enabled()
    page.locator('#prompt').fill('SLOW LONG stream interruption')
    page.locator('#send').click()
    output = page.locator('.msg.asst .md').last
    expect(output).to_contain_text('Line 0:')
    expect(page.locator('.run-phase')).to_have_text('Writing...')
    before = output.inner_text()
    arena.process.kill()
    arena.stop()
    try:
        expect(page.locator('.message-status').last).to_contain_text('No automatic resend')
        assert output.inner_text().startswith(before)
        assert len(engine.requests) == 1
    finally:
        arena.start()
    expect(page.locator('.msg.asst').last.get_by_role('button', name='Try again').first).to_be_attached()
    assert len(engine.requests) == 1
