"""Room source picker and participant carry-over in the browser."""
import time

import pytest
from playwright.sync_api import expect

from conftest import open_listed
from test_agora import configured_room

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


def test_new_room_keeps_participants_and_room_sources(page, arena, engine):
    rid = configured_room(arena, models=('alpha', 'beta'), config={'speakers': 2, 'reply_limit': 0})
    page.evaluate('(id)=>{localStorage.setItem("tqa.room.id",id);localStorage.setItem("tqa.room.mode","true")}', rid)
    page.reload()
    expect(page.locator('#roomMembers')).to_contain_text('@alpha')
    source_id = page.locator('#roomList').input_value()
    page.get_by_role('button', name='New room').click()
    page.locator('#roomCreate').click()
    expect(page.locator('#roomList')).not_to_have_value(source_id)
    expect(page.locator('#roomMembers')).to_contain_text('@alpha')
    expect(page.locator('#roomMembers')).to_contain_text('@beta')
    new_id = page.evaluate('localStorage.getItem("tqa.room.id")')

    page.locator('#roomFileInput').set_input_files({
        'name': 'brief.txt', 'mimeType': 'text/plain',
        'buffer': b'Attached evidence: retention improved.',
    })
    expect(page.locator('#roomAttachments')).to_contain_text('brief.txt')
    page.locator('#roomPrompt').click()  # stays in use beside the open room settings
    page.locator('#roomPlus').click()
    page.get_by_role('menuitem', name='Attach a link').click()
    page.get_by_label('Web link').fill(f'http://127.0.0.1:{engine.server_port}/linked-page')
    page.get_by_role('button', name='Add link').click()
    expect(page.locator('#roomAttachments')).to_contain_text('Fixture research note')
    page.get_by_label('Room message', exact=True).fill('@alpha Compare the attached file and page.')
    page.get_by_role('button', name='Send to room', exact=True).click()
    expect(page.locator('#roomStatus')).to_have_text('Ready', timeout=15000)
    human = page.locator('.room-message[data-kind="human"]').last
    expect(human).to_contain_text('brief.txt')
    expect(human).to_contain_text('Fixture research note')
    page.wait_for_function('''async id => {
      const response = await fetch('/api/rooms/' + id);
      const room = await response.json();
      return !room.running && room.messages.some(message => message.author === 'human');
    }''', arg=new_id)
    deadline = time.monotonic() + 5
    saved = arena.get('/api/rooms/' + new_id).json()
    human_messages = [m for m in saved['messages'] if m['author'] == 'human']
    while not human_messages and time.monotonic() < deadline:
        time.sleep(.05)
        saved = arena.get('/api/rooms/' + new_id).json()
        human_messages = [m for m in saved['messages'] if m['author'] == 'human']
    assert saved['participants']
    assert human_messages, {'room_id': new_id, 'running': saved.get('running'), 'messages': saved['messages']}
    human = human_messages[0]
    assert {a['name'] for a in human['attachments']} == {'brief.txt', 'Fixture research note.txt'}


def test_file_upload_stays_with_original_room_when_switching(page, arena):
    first = arena.post('/api/rooms', {}).json()['id']
    second = arena.post('/api/rooms', {}).json()['id']
    page.goto(arena.url + '/?room=' + first)
    expect(page.locator('#roomAttachFiles')).to_be_enabled()
    expect(page.locator(f'#sidebarChats [data-id="{second}"] .side-open')).to_be_attached()
    # Both DOM events run in one task, before the real upload can finish.
    page.evaluate('''second => {
        const transfer = new DataTransfer();
        transfer.items.add(new File(['Original room evidence'], 'original.txt', {type:'text/plain'}));
        const input = document.getElementById('roomFileInput');
        input.files = transfer.files;
        input.dispatchEvent(new Event('change', {bubbles:true}));
        document.querySelector(`#sidebarChats [data-id="${second}"] .side-open`).click();
    }''', second)
    page.wait_for_function('id => JSON.parse(localStorage.getItem("tqa.room.attachments."+id)||"[]").length===1', arg=first)
    expect(page.locator('#roomList')).to_have_value(second)
    expect(page.locator('#roomAttachments .attachment')).to_have_count(0)
    assert page.evaluate('id => JSON.parse(localStorage.getItem("tqa.room.attachments."+id)||"[]")', second) == []
    open_listed(page, first)
    expect(page.locator('#roomAttachments')).to_contain_text('original.txt')
    page.reload()
    expect(page.locator('#roomAttachments')).to_contain_text('original.txt')


def test_link_fetch_stays_with_original_room_when_switching(page, arena, engine, monkeypatch):
    import threading
    started, release = threading.Event(), threading.Event()
    handler = engine.RequestHandlerClass
    original = handler.do_GET

    def delayed_page(self):
        if self.path == '/linked-page':
            started.set()
            release.wait(timeout=10)
        return original(self)

    monkeypatch.setattr(handler, 'do_GET', delayed_page)
    first = arena.post('/api/rooms', {}).json()['id']
    second = arena.post('/api/rooms', {}).json()['id']
    page.goto(arena.url + '/?room=' + first)
    page.locator('#roomPlus').click()
    expect(page.locator('#roomAttachLink')).to_be_enabled()
    page.locator('#roomAttachLink').click()
    page.get_by_label('Web link').fill(f'http://127.0.0.1:{engine.server_port}/linked-page')
    page.locator('#roomLinkAdd').click()
    try:
        assert started.wait(timeout=5)
        open_listed(page, second)
        expect(page.locator('#roomStatus')).to_have_text('Ready')
        page.get_by_label('Web link').fill('https://example.com/second-room')
        release.set()
        page.wait_for_function('id => JSON.parse(localStorage.getItem("tqa.room.attachments."+id)||"[]").length===1', arg=first)
        expect(page.locator('#roomAttachments .attachment')).to_have_count(0)
        expect(page.get_by_label('Web link')).to_have_value('https://example.com/second-room')
        open_listed(page, first)
        expect(page.locator('#roomAttachments')).to_contain_text('Fixture research note')
        page.reload()
        expect(page.locator('#roomAttachments')).to_contain_text('Fixture research note')
    finally:
        release.set()
