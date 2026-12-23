"""Discussion controls must preserve work and communicate the active state."""
import re

import pytest
from playwright.sync_api import expect
from conftest import choose_model, open_listed
from test_agora import configured_room

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


def open_mobile_room_settings(page):
    page.locator("#moreMenuToggle").click()
    page.locator("#roomMenuSettings").click()


def test_idle_discussion_actions_and_draft(page, arena):
    rid = configured_room(arena, models=("alpha",), config={"reply_limit": 0})
    page.goto(arena.url + "/?room=" + rid)
    expect(page.locator("#roomMembers")).to_contain_text("@alpha")
    expect(page.get_by_role("button", name="Stop discussion")).to_be_hidden()
    expect(page.get_by_role("button", name="Send to room")).to_be_disabled()
    page.get_by_label("Room message", exact=True).fill("@alpha hello")
    expect(page.get_by_role("button", name="Send to room")).to_be_enabled()
    page.get_by_role("button", name="Send to room").click()
    expect(page.locator("#roomThread")).to_contain_text("NEW_POINT_alpha")
    expect(page.locator("#roomStatus")).to_have_text("Ready")
    expect(page.get_by_role("button", name="Stop discussion")).to_be_hidden()


def test_room_rules_survive_participant_refresh(page, arena):
    rid = configured_room(arena, models=("alpha",), config={"reply_limit": 0})
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(arena.url + "/?room=" + rid)
    expect(page.locator("#roomMembers")).to_contain_text("@alpha")
    expect(page.locator("#roomSetupToggle")).to_be_hidden()
    expect(page.locator(".room-display-controls")).to_be_hidden()
    page.locator("#moreMenuToggle").click()
    expect(page.locator("#roomMenuSettings")).to_be_visible()
    expect(page.locator("#roomMenuCompact")).to_be_visible()
    page.locator("#roomMenuSettings").click()
    expect(page.locator("#roomSetupToggle")).to_have_attribute("aria-expanded", "true")
    page.get_by_role("tab", name="Rules").click()
    for target, value in (("roomSpeakers", "3"), ("roomLimit", "3")):
        with page.expect_response(lambda r: r.request.method == "PATCH" and r.url.endswith("/settings")) as saved:
            page.locator(f'[data-seg-target="{target}"][data-seg-value="{value}"]').click()
        assert saved.value.ok
    with page.expect_response(lambda r: r.request.method == "PATCH" and r.url.endswith("/settings")) as saved:
        page.get_by_role("combobox", name="Who writes the summary").select_option("alpha")
    assert saved.value.ok
    expect(page.locator("#roomSettingsHint")).to_have_text("Settings saved")
    page.get_by_role("tab", name="People").click()
    page.locator("#roomPeopleAdd").click()
    page.locator("#personDialog").get_by_label("Name", exact=True).fill("helper")
    page.locator("#roomAdd").click()
    expect(page.locator("#roomPeople")).to_contain_text("@helper")
    page.get_by_role("tab", name="Rules").click()
    expect(page.locator('[data-seg-target="roomSpeakers"][data-seg-value="3"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator('[data-seg-target="roomLimit"][data-seg-value="3"]')).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_role("combobox", name="Who writes the summary")).to_have_value("alpha")
    settings = arena.get(f"/api/rooms/{rid}").json()["settings"]
    assert (settings["speakers"], settings["reply_limit"], settings["chair"]) == (3, 3, "alpha")


def test_mobile_discussion_controls_do_not_overflow(page, arena):
    rid = configured_room(arena, models=("alpha", "beta"), config={"reply_limit": 0})
    page.set_viewport_size({"width": 360, "height": 780})
    page.goto(arena.url + "/?room=" + rid)
    expect(page.locator("#roomMembers")).to_contain_text("@alpha")
    expect(page.locator("#chatTitle")).to_have_text("@alpha, @beta")
    expect(page.locator("#roomList")).to_be_hidden()
    expect(page.locator("#roomNew")).to_be_hidden()
    expect(page.locator("#roomSetupToggle")).to_be_hidden()
    page.locator("#moreMenuToggle").click()
    page.locator("#roomMenuSettings").click()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.locator("#roomComposer").bounding_box()["y"] + page.locator("#roomComposer").bounding_box()["height"] <= 780
    page.locator("#roomPeopleAdd").click()
    assert page.locator("#roomProfile").bounding_box()["width"] >= 200
    page.keyboard.press("Escape")
    page.get_by_role("tab", name="Rules").click()
    chair = page.get_by_role("combobox", name="Who writes the summary")
    chair.scroll_into_view_if_needed()
    assert chair.bounding_box()["width"] >= 200
    page.get_by_role("button", name="Close room settings").click()
    empty = page.locator("#roomComposer").bounding_box()["height"]
    assert empty <= 130  # the thread keeps the screen while nothing is typed
    page.get_by_label("Room message", exact=True).fill("@alpha Mobile composer check\nsecond line\nthird line")
    assert page.locator("#roomComposer").bounding_box()["height"] > empty
    page.get_by_label("Room message", exact=True).press("Enter")
    expect(page.locator('.room-message[data-kind="human"]')).to_contain_text("Mobile composer check")
    assert page.locator("#roomComposer").bounding_box()["height"] == empty


def test_mobile_room_switching_and_new_room_live_in_the_sidebar(page, arena):
    first = arena.post("/api/rooms", {}).json()["id"]
    second = arena.post("/api/rooms", {}).json()["id"]
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(arena.url + "/?room=" + first)
    expect(page.locator("#roomList")).to_have_value(first)
    expect(page.locator("#chatTitle")).to_have_text("New room")  # a room without people or messages
    page.screenshot(path="test-results/mobile-room-header.png", full_page=True)

    page.locator("#sidebarToggle").click()
    expect(page.locator("#sidebarChats .side-open")).to_have_count(2)
    expect(page.locator(f'#sidebarChats [data-id="{first}"] .side-open')).to_have_attribute("aria-current", "true")
    page.screenshot(path="test-results/mobile-room-menu.png", full_page=True)
    # Two empty rooms have the same name; the time tells them apart.
    expect(page.locator("#sidebarChats .side-open small")).to_have_count(2)
    open_listed(page, second)
    expect(page.locator("#chatSidebar")).to_be_hidden()
    page.locator("#sidebarToggle").click()
    expect(page.locator(f'#sidebarChats [data-id="{second}"] .side-open')).to_have_attribute("aria-current", "true")
    page.locator("#sidebarClose").click()
    expect(page.locator("#roomList")).to_have_value(second)

    page.locator("#sidebarToggle").click()
    page.locator("#roomNew").click()
    expect(page.locator("#chatSidebar")).to_be_hidden()
    page.get_by_role("dialog", name="New room").get_by_role("button", name="Create room").click()
    expect(page.locator("#roomList")).not_to_have_value(second)


def test_stream_never_duplicates_a_reply(page, arena):
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'writer'}).json()
    assert arena.post(f'/api/rooms/{rid}/participants', {'slug': 'writer', 'profile_id': profile['id']}).status_code == 200
    page.goto(arena.url + '/?room=' + rid)
    expect(page.locator('#roomMembers')).to_contain_text('@writer')
    page.evaluate('''() => {
        window.roomDuplicateSeen = false;
        new MutationObserver(() => {
            const keys = [...document.querySelectorAll('#roomThread article[data-kind=model]')].map(a => a.dataset.collapseKey);
            if (new Set(keys).size !== keys.length) window.roomDuplicateSeen = true;
        }).observe(document.querySelector('#roomThread'), {childList: true});
    }''')
    page.get_by_label('Room message', exact=True).fill('@writer SLOW hello')
    page.get_by_role('button', name='Send to room', exact=True).click()
    expect(page.locator('#roomStatus')).to_have_text('Ready', timeout=30000)
    expect(page.locator('.room-message[data-kind=model]')).to_have_count(1)
    assert not page.evaluate('window.roomDuplicateSeen')


def test_profile_settings_wait_for_capability_discovery(page, arena, engine, monkeypatch):
    import threading
    started = threading.Event()
    release = threading.Event()
    handler = engine.RequestHandlerClass
    original = handler.do_GET

    def slow_models(self):
        if self.path.endswith('/models'):
            started.set()
            release.wait(timeout=10)
        return original(self)

    monkeypatch.setattr(handler, 'do_GET', slow_models)
    try:
        page.reload(wait_until='domcontentloaded')
        assert started.wait(timeout=5)
        settings = page.locator('.pane .cfg').first
        expect(settings).to_be_disabled()
        release.set()
        expect(settings).to_be_enabled(timeout=10000)
        settings.click()
        expect(page.locator('#param-level')).to_be_enabled()
        assert page.locator('#param-level').get_attribute('min') == '0'
    finally:
        release.set()


def test_profile_edit_and_delete_on_mobile(page, arena):
    rid = configured_room(arena, models=('alpha',), config={'reply_limit': 0})
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model',
                          'name': 'Editable', 'params': {'temperature': 0.3},
                          'tools': ['web_search']}).json()
    page.set_viewport_size({'width': 360, 'height': 780})
    page.goto(arena.url + '/?view=settings&section=profiles')
    card = page.locator(f'[data-profile="{profile["id"]}"]')
    expect(card).to_contain_text('Can use: Web search')
    card.get_by_role('button', name='Edit Editable').click()
    dialog = page.get_by_role('dialog', name='Edit Editable')
    box = dialog.bounding_box()
    assert box['width'] == 360 and box['height'] == 780
    expect(dialog.get_by_label('Profile name')).to_have_value('Editable')
    dialog.get_by_label('Profile name').fill('Updated')
    dialog.get_by_role('button', name='Save profile').click()
    expect(page.locator('#notice')).to_have_text('Updated is saved.')
    updated = next(p for p in arena.get('/api/profiles').json()['profiles'] if p['id'] == profile['id'])
    assert updated['name'] == 'Updated'
    assert updated['params']['temperature'] == 0.3
    assert updated['tools'] == ['web_search']
    card.get_by_role('button', name='Edit Updated').click()
    page.locator('#roomProfileDelete').click()
    page.get_by_role('alertdialog').get_by_role('button', name='Delete profile').click()
    expect(page.locator('#notice')).to_have_text('Profile deleted.')
    expect(card).to_have_count(0)
    assert all(p['id'] != profile['id'] for p in arena.get('/api/profiles').json()['profiles'])
    page.get_by_role('button', name='Edit alpha').click()
    page.locator('#roomProfileDelete').click()
    expect(page.locator('#profileError')).to_contain_text('used by 1 Room')
    assert arena.get('/api/rooms/' + rid).json()['participants'][0]['slug'] == 'alpha'


def test_profile_form_creates_with_the_chosen_model(page, arena):
    page.set_viewport_size({'width': 360, 'height': 780})
    page.goto(arena.url + '/?view=settings&section=profiles')
    expect(page.locator('#profileCards')).to_contain_text('No profiles yet')
    page.locator('#openProfiles').click()
    dialog = page.get_by_role('dialog', name='New profile')
    dialog.get_by_role('button', name='Save profile').click()
    expect(dialog.get_by_role('alert')).to_have_text('Enter a profile name first.')
    expect(dialog.get_by_label('Profile name')).to_be_focused()
    choose_model(dialog, 'fixture-vision')
    dialog.get_by_label('Profile name').fill('New mobile profile')
    dialog.get_by_label('Instructions (optional)').fill('Answer briefly.')
    dialog.get_by_role('button', name='Save profile').click()
    expect(page.locator('#profileCards')).to_contain_text('New mobile profile')
    saved = next(p for p in arena.get('/api/profiles').json()['profiles'] if p['name'] == 'New mobile profile')
    assert (saved['engine'], saved['model'], saved['params']['system']) == ('fixture', 'fixture-vision', 'Answer briefly.')


def test_profile_model_list_unavailable_allows_manual_id(page, arena):
    cfg = arena.get('/api/config').json()
    cfg['engines'].append({'id': 'offline', 'name': 'Offline tqserve', 'kind': 'tqllm',
                           'base_url': 'http://127.0.0.1:1/v1', 'model': ''})
    import httpx
    assert httpx.put(arena.url + '/api/config', json=cfg).status_code == 200
    page.set_viewport_size({'width': 360, 'height': 780})
    page.goto(arena.url + '/?view=settings&section=profiles')
    page.locator('#openProfiles').click()
    dialog = page.locator('#profilePage')
    model = dialog.get_by_role('combobox', name='Model', exact=True)
    expect(model.locator('option[value="m:fixture|fixture-vision"]')).to_be_attached()
    model.select_option(value='t:offline')
    expect(dialog.get_by_label('Model name')).to_be_focused()
    dialog.get_by_label('Model name').fill('custom-model')
    dialog.get_by_label('Profile name').fill('Offline model')
    dialog.get_by_role('button', name='Save profile').click()
    expect(page.locator('#profileCards')).to_contain_text('custom-model on Offline tqserve')
    saved = next(p for p in arena.get('/api/profiles').json()['profiles'] if p['name'] == 'Offline model')
    assert saved['engine'] == 'offline' and saved['model'] == 'custom-model'


@pytest.mark.parametrize('leave', ['Close', 'Cancel', 'Escape'])
def test_new_profile_starts_clean_after_an_edit_was_left(page, arena, leave):
    arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Old', 'params': {'system': 'Old text'}, 'tools': ['web_search']})
    page.set_viewport_size({'width': 360, 'height': 780})
    page.goto(arena.url + '/?view=settings&section=profiles')
    page.get_by_role('button', name='Edit Old').click()
    dialog = page.locator('#profilePage')
    dialog.get_by_label('Profile name').fill('Not saved')
    if leave == 'Escape':
        page.keyboard.press('Escape')
    else:
        dialog.get_by_role('button', name=leave, exact=True).click()
    expect(dialog).to_have_count(0)
    page.locator('#openProfiles').click()
    expect(dialog.get_by_label('Profile name')).to_have_value('')
    expect(dialog.get_by_label('Instructions (optional)')).to_have_value('')
    expect(dialog.get_by_label('Web search')).not_to_be_checked()
    assert [p['name'] for p in arena.get('/api/profiles').json()['profiles']] == ['Old']


@pytest.mark.parametrize('width', [320, 360, 390, 430])
def test_mobile_profile_form_fits_the_screen(page, arena, width, tmp_path):
    rid = configured_room(arena, models=('alpha',), config={'reply_limit': 0})
    page.set_viewport_size({'width': width, 'height': 720})
    page.goto(arena.url + '/?room=' + rid)
    expect(page.locator('#roomMembers')).to_contain_text('@alpha')
    open_mobile_room_settings(page)
    page.get_by_role('button', name='Edit @alpha').click()
    page.locator('#openProfilePage').click()
    dialog = page.locator('#profilePage')
    expect(dialog).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert dialog.evaluate('(e) => e.scrollWidth <= e.clientWidth')
    for control in dialog.locator('input:visible, select:visible, textarea:visible, button:visible').all():
        box = control.bounding_box()
        assert box and box['x'] >= 0 and box['x'] + box['width'] <= width
    page.locator('#rpSave').scroll_into_view_if_needed()
    button_box = page.locator('#rpSave').bounding_box()
    assert button_box['y'] >= 0 and button_box['y'] + button_box['height'] <= 720
    page.screenshot(path=str(tmp_path / f'profile-{width}.png'))
    page.locator('#rpCancel').click()
    page.get_by_role('button', name='Close room settings').click()
    expect(page.get_by_label('Room message', exact=True)).to_be_visible()


def test_taken_profile_name_keeps_the_form_open(page, arena):
    for name in ('First', 'Second'):
        arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': name})
    page.goto(arena.url + '/?view=settings&section=profiles')
    page.get_by_role('button', name='Edit First').click()
    dialog = page.locator('#profilePage')
    dialog.get_by_label('Profile name').fill('second')
    dialog.get_by_role('button', name='Save profile').click()
    expect(dialog.get_by_role('alert')).to_contain_text('already has a profile with this name')
    expect(dialog.get_by_label('Profile name')).to_have_value('second')


def test_room_rules_disable_during_reply_and_save_when_idle(page, arena, tmp_path):
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    profile = arena.post('/api/profiles', {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Reviewer'}).json()
    assert arena.post(f'/api/rooms/{rid}/participants', {'slug': 'reviewer', 'profile_id': profile['id']}).status_code == 200
    page.goto(arena.url + '/?room=' + rid)
    expect(page.locator('#roomMembers')).to_contain_text('@reviewer')
    page.get_by_label('Room message', exact=True).fill('@reviewer SLOW LONG')
    with page.expect_response(lambda response: response.url.endswith(f'/api/rooms/{rid}/messages') and response.request.method == 'POST'):
        page.locator('#roomSend').click()
    expect(page.locator('#roomStop')).to_be_enabled()
    try:
        page.locator('#roomSetupToggle').click()
        page.locator('[data-room-tab="rules"]').click()
        page.screenshot(path=str(tmp_path / 'room-rules-busy.png'))
        for button in page.locator('[data-seg-target]').all():
            expect(button).to_be_disabled()
        expect(page.get_by_role('combobox', name='Who writes the summary')).to_be_disabled()
        assert arena.get(f'/api/rooms/{rid}').json()['settings']['speakers'] == 1
    finally:
        arena.post(f'/api/rooms/{rid}/stop', {})
    button = page.locator('[data-seg-target="roomSpeakers"][data-seg-value="3"]')
    expect(button).to_be_enabled(timeout=10000)
    button.click()
    expect(page.locator('#roomSettingsHint')).to_have_text('Settings saved')
    assert arena.get(f'/api/rooms/{rid}').json()['settings']['speakers'] == 3


def test_failed_reply_opens_its_participants_profile(page, arena):
    unused = arena.post('/api/profiles', {
        'engine': 'fixture', 'model': 'fixture-model', 'name': 'Another profile',
    }).json()
    profile = arena.post('/api/profiles', {
        'engine': 'fixture', 'model': 'fixture-model', 'name': 'Room profile',
    }).json()
    rid = arena.post('/api/rooms', {'settings': {'reply_limit': 0}}).json()['id']
    assert arena.post(f'/api/rooms/{rid}/participants', {
        'slug': 'reviewer', 'profile_id': profile['id'],
    }).status_code == 200
    page.set_viewport_size({'width': 360, 'height': 780})
    page.goto(arena.url + '/?room=' + rid)
    expect(page.locator('#roomMembers')).to_contain_text('@reviewer')
    page.get_by_label('Room message', exact=True).fill('@reviewer HTTP_ERROR')
    page.get_by_role('button', name='Send to room', exact=True).click()
    failed = page.locator('#roomThread .room-error')
    expect(failed).to_contain_text('@reviewer could not answer')
    failed.get_by_role('button', name='Choose another model').click()
    dialog = page.get_by_role('dialog', name='Edit @reviewer')
    expect(dialog.get_by_role('combobox', name='Model').locator('option:checked')).to_have_text('Room profile (fixture-model)')
    dialog.get_by_role('button', name='Instructions and tools of this profile').click()
    form = page.get_by_role('dialog', name='Edit Room profile')
    expect(form).to_contain_text('Changes apply wherever this profile is used.')
    choose_model(form, 'fixture-vision')
    form.get_by_label('Profile name').fill('Recovered profile')
    form.get_by_role('button', name='Save profile').click()
    expect(form).to_have_count(0)
    open_mobile_room_settings(page)
    people = page.locator('#roomPeople')
    expect(people).to_contain_text('Recovered profile')
    people.get_by_role('button', name='Edit @reviewer').click()
    expect(dialog.get_by_role('combobox', name='Model').locator('option:checked')).to_have_text('Recovered profile (fixture-vision)')
    profiles = {p['id']: p for p in arena.get('/api/profiles').json()['profiles']}
    assert profiles[profile['id']]['model'] == 'fixture-vision'
    assert profiles[unused['id']]['name'] == 'Another profile'


@pytest.mark.parametrize('width', [320, 360, 390])
def test_room_button_labels_stay_inside_buttons(page, arena, width):
    rid = configured_room(arena, models=('alpha',), config={'reply_limit': 0})
    page.set_viewport_size({'width': width, 'height': 780})
    page.goto(f'{arena.url}/?room={rid}')
    expect(page.locator('#roomMembers')).to_contain_text('@alpha')
    page.get_by_label('Room message', exact=True).click()
    page.locator('#roomPlus').click()
    page.get_by_role('menuitem', name='Attach a link').click()

    def clipped_labels(selector):
        return page.locator(selector).evaluate_all('''buttons => buttons.flatMap(button => {
            const box = button.getBoundingClientRect();
            if (!box.width || !box.height || button.closest('[hidden]')) return [];
            const walker = document.createTreeWalker(button, NodeFilter.SHOW_TEXT);
            const clipped = [];
            while (walker.nextNode()) {
                const node = walker.currentNode;
                if (!node.textContent.trim()) continue;
                const range = document.createRange();
                range.selectNodeContents(node);
                for (const text of range.getClientRects()) {
                    if (text.width && (text.left < box.left - 1 || text.right > box.right + 1 ||
                        text.top < box.top - 1 || text.bottom > box.bottom + 1)) clipped.push(node.textContent.trim());
                }
            }
            return clipped;
        })''')

    assert clipped_labels('#roomComposer button') == []
    page.get_by_role('button', name='Cancel link').click()
    open_mobile_room_settings(page)
    assert clipped_labels('#roomSetup button') == []
    page.get_by_role('button', name='Edit @alpha').click()
    expect(page.get_by_role('dialog', name='Edit @alpha')).to_be_visible()
    assert clipped_labels('#personDialog button') == []
    page.locator('#openProfilePage').click()
    expect(page.locator('#profilePage')).to_be_visible()
    assert clipped_labels('#profilePage button') == []


def test_edit_room_participants_own_profile_on_mobile(page, arena):
    rid = configured_room(arena, models=('alpha', 'beta'))
    page.set_viewport_size({'width': 360, 'height': 780})
    page.goto(arena.url + '/?room=' + rid)
    open_mobile_room_settings(page)
    page.get_by_role('button', name='Edit @beta').click()
    dialog = page.get_by_role('dialog', name='Edit @beta')
    expect(dialog.get_by_label('Name', exact=True)).to_be_focused()
    dialog.locator('#openProfilePage').click()
    page.get_by_label('Profile name').fill('Primary reviewer')
    page.locator('#rpSave').click()
    expect(page.locator('#profilePage')).to_have_count(0)
    expect(page.locator('#roomPeople li').filter(has_text='@beta')).to_contain_text('Primary reviewer')
    expect(page.locator('#roomPeople li').filter(has_text='@alpha')).not_to_contain_text('Primary reviewer')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path="test-results/mobile-room-participant-profiles.png")


def test_another_model_for_one_person(page, arena):
    rid = configured_room(arena, models=('alpha', 'beta'), config={'reply_limit': 0})
    page.goto(arena.url + '/?room=' + rid)
    page.locator('#roomSetupToggle').click()
    page.get_by_role('button', name='Edit @beta').click()
    dialog = page.get_by_role('dialog', name='Edit @beta')
    choose_model(dialog, 'fixture-vision')
    dialog.get_by_label('Pause: this person does not answer').check()
    dialog.get_by_role('button', name='Save', exact=True).click()
    expect(dialog).to_have_count(0)
    expect(page.locator('#roomMembers')).to_contain_text('@beta / fixture-vision (paused)')
    beta = next(p for p in arena.get('/api/rooms/' + rid).json()['participants'] if p['slug'] == 'beta')
    profile = next(p for p in arena.get('/api/profiles').json()['profiles'] if p['id'] == beta['profile_id'])
    assert (profile['engine'], profile['model'], beta['role'], beta['muted'], beta['budget']['cooldown']) == ('fixture', 'fixture-vision', 'reviewer', True, 0)


@pytest.mark.critical
def test_enter_follows_the_same_setting_as_in_a_chat(page, arena):
    rid = configured_room(arena, models=("alpha",), config={"reply_limit": 0})
    page.goto(arena.url + '/?room=' + rid)
    box = page.locator('#roomPrompt')
    sent = page.locator('#roomThread').get_by_text('First line', exact=False)
    page.evaluate('enterToSend = false')
    box.fill('First line')
    box.press('Enter')
    expect(box).to_have_value('First line\n')
    expect(sent).to_have_count(0)
    page.evaluate('enterToSend = true')
    box.press('Shift+Enter')
    expect(box).to_have_value('First line\n\n')
    box.press('Enter')
    expect(box).to_have_value('')
    expect(sent.first).to_be_visible()
