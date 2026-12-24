"""Regression coverage for the tqArena UI polish pass (2026-12-10)."""
import re

import pytest
from playwright.sync_api import expect

from conftest import go
from test_agora import configured_room
from test_modes_e2e import fresh, show_full_controls
from test_regressions_e2e import finished, generate

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


def test_sidebar_and_starters_do_not_get_spurious_icons(page):
    fresh(page)
    # An icon is drawn only where data-icon asks for one, never guessed from the words.
    guessed = "[...document.querySelectorAll('button')].filter(b => !b.dataset.icon && (b.querySelector('svg') || getComputedStyle(b, '::before').content !== 'none')).map(b => b.outerHTML.slice(0, 100))"
    assert page.evaluate(guessed) == []
    generate(page, 'Delete keys and remove trash')
    finished(page)
    expect(page.locator('#sidebarChats button').first).to_contain_text('Delete keys and remove trash')
    expect(page.locator('#sidebarChats .side-open[data-icon]')).to_have_count(0)
    assert page.evaluate(guessed) == []


def test_user_bubble_separates_actions_outside_pill(page):
    fresh(page)
    page.set_viewport_size({'width': 1280, 'height': 900})
    generate(page, 'Short reply')
    finished(page)
    msg = page.locator('.msg.user').first
    bubble = msg.locator('> .user-bubble')
    actions = msg.locator('> .message-actions')
    expect(bubble).to_be_visible()
    msg.hover()
    expect(actions).to_be_visible()
    bubble_box = bubble.bounding_box()
    actions_box = actions.bounding_box()
    assert actions_box['y'] >= bubble_box['y'] + bubble_box['height'] - 1


def test_settings_close_with_the_button_and_with_escape(page):
    fresh(page)
    page.set_viewport_size({'width': 1280, 'height': 900})
    close = page.locator('#placeClose')
    expect(close).to_be_hidden()
    for place in ('settings', 'addins', 'chats'):
        go(page, place)
        close.click()
        expect(page.locator('#prompt')).to_be_visible()
        expect(close).to_be_hidden()
    go(page, 'settings', 'appearance')
    go(page, 'addins')
    page.keyboard.press('Escape')  # not back to Settings, but to the chat behind both
    expect(page.locator('#prompt')).to_be_visible()
    go(page, 'settings', 'appearance')
    before = page.evaluate('getComputedStyle(document.body).backgroundColor')
    page.get_by_role('button', name='Ocean', exact=True).click()
    assert page.evaluate('getComputedStyle(document.body).backgroundColor') != before


def test_one_look_for_every_page_and_loom(page):
    fresh(page)
    page.set_viewport_size({'width': 1280, 'height': 900})
    root = page.locator('html')
    go(page, 'settings', 'appearance')
    page.get_by_role('button', name='Light', exact=True).click()
    expect(root).to_have_attribute('data-theme', 'light')
    season = page.get_by_role('switch', name='Christmas decoration')
    expect(season).not_to_be_checked()

    page.get_by_role('button', name='Christmas', exact=True).click()
    expect(root).to_have_attribute('data-accent', 'christmas')
    expect(root).to_have_attribute('data-theme', 'light')  # a colour does not change light or dark
    expect(season).to_be_checked()  # Christmas brings its decoration
    assert page.evaluate("getComputedStyle(document.body, '::before').animationName") == 'season-snow'
    expect(page.locator('.season-sleigh')).to_have_count(1)
    shown = page.evaluate("""async () => {
      const css = await (await fetch('/static/ui/season.css')).text(), names = [...css.matchAll(/url\\(([^)]+)\\)/g)].map(m => m[1]);
      return Promise.all(names.map(name => new Promise(done => { const i = new Image(); i.onload = () => done(i.naturalWidth > 0); i.onerror = () => done(name); i.src = '/static/ui/' + name; })));
    }""")
    assert len(shown) == 6 and all(x is True for x in shown), shown
    carrots = "getComputedStyle(document.querySelector('#mainComposer'), '::before').content"
    assert page.evaluate(carrots) == 'none'
    assert page.evaluate("document.querySelector('#stop').hidden = false, " + carrots) != 'none'
    page.evaluate("document.querySelector('#stop').hidden = true")
    page.emulate_media(reduced_motion='reduce')
    assert page.evaluate("getComputedStyle(document.querySelector('.season-sleigh')).animationName") == 'none'
    page.emulate_media(reduced_motion='no-preference')
    assert page.evaluate('document.documentElement.scrollHeight <= innerHeight')

    page.get_by_role('button', name='Violet', exact=True).click()
    expect(season).not_to_be_checked()
    page.get_by_role('button', name='Dark', exact=True).click()
    page.get_by_role('tab', name='Chat', exact=True).click()
    page.get_by_role('switch', name='Expert controls').check()
    expect(page.locator('body')).not_to_have_class(re.compile(r'\beasy\b'))
    go(page, 'addins')
    page.get_by_role('switch', name='Tasks and agents').check()
    go(page, 'tasks')
    inside = page.frame_locator('#loomFrame').locator('html')
    expect(inside).to_have_attribute('data-accent', 'violet')
    expect(inside).to_have_attribute('data-theme', 'dark')
    page.goto(page.url.split('?')[0] + 'notebook')
    expect(page.locator('html')).to_have_attribute('data-accent', 'violet')


def test_memory_open_source_message_navigates_and_highlights(page):
    fresh(page)
    generate(page, 'Source provenance anchor prompt')
    finished(page)
    page.locator('.msg.user').first.hover()
    page.locator('.msg.user').first.get_by_role('button', name='More for this message').click()
    page.get_by_role('menuitem', name='Remember this').click()
    memory = page.get_by_role('dialog', name='Remember this')
    memory.get_by_label('Project', exact=True).fill('provenance')
    memory.get_by_label('What to remember', exact=True).fill('Anchor prompt saved for provenance test.')
    memory.get_by_role('button', name='Save memory').click()
    expect(memory.get_by_role('status')).to_contain_text('Saved to provenance.')
    memory.get_by_role('button', name='Close').click()

    page.locator('#sidebarNew').click()
    expect(page.locator('.msg.user')).to_have_count(0)

    go(page, 'library')
    page.get_by_role('tab', name='Memory').click()
    page.get_by_role('button', name='More for this memory').first.click()
    page.get_by_role('menuitem', name='Open the message').click()
    expect(page.locator('#libraryView')).to_be_hidden()
    expect(page.locator('.msg.user.source-highlight')).to_contain_text('Source provenance anchor prompt')


def test_pasted_url_preview_chips_can_be_dismissed_before_send(page):
    fresh(page)
    prompt = page.locator('#prompt')
    prompt.fill('Compare https://example.com/one and https://example.org/two')
    chips = page.locator('#attachments .attachment-link-preview')
    expect(chips).to_have_count(2)
    chips.first.get_by_role('button').click()
    expect(chips).to_have_count(1)
    expect(chips.first).to_contain_text('example.org/two')


def test_room_crew_ui_setup_autocomplete_and_approval_bar(page, arena):
    rid = configured_room(arena, models=('orc', 'w1'), config={'reply_limit': 0})
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(arena.url + '/?room=' + rid)

    room_prompt = page.get_by_label('Room message', exact=True)
    room_prompt.fill('/cre')
    expect(page.locator('#roomSuggest')).to_be_visible()
    expect(page.locator('#roomSuggest')).to_contain_text('/crew go')
    room_prompt.fill('')

    page.locator('#roomSetupToggle').click()
    page.locator('[data-room-tab="crew"]').click()
    page.get_by_label('Crew task for @alpha', exact=True).select_option('orchestrator')
    page.get_by_label('Crew task for @beta', exact=True).select_option('worker')
    page.get_by_label('Ask me questions first').uncheck()
    page.get_by_role('button', name='Save crew', exact=True).click()
    expect(page.locator('#roomSetupMsg')).to_contain_text('Crew settings saved.')

    room = arena.get('/api/rooms/' + rid).json()
    crew_cfg = room['settings']['crew']
    assert crew_cfg['roles']['alpha']['kind'] == 'orchestrator'
    assert crew_cfg['roles']['beta']['kind'] == 'worker'
    assert crew_cfg['interview'] is False

    # Seed an approval state and verify the inline Crew bar surfaces Approve & Run / Reset.
    crew_cfg['state'] = {
        'phase': 'approval',
        'goal': 'Build widget',
        'tasks': [{'id': 'T1', 'owner': 'beta', 'title': 'Draft widget'}],
    }
    import httpx
    assert httpx.patch(arena.url + f'/api/rooms/{rid}/settings', json={'crew': crew_cfg}).status_code == 200
    page.reload()
    bar = page.locator('#roomCrewBar')
    expect(bar).to_be_visible()
    expect(bar).to_contain_text('Crew plan ready (1 task)')
    expect(bar).to_contain_text('T1 -> @beta: Draft widget')
    bar.get_by_role('button', name='Reset', exact=True).click()
    expect(bar).to_be_hidden()
    expect(page.locator('#roomThread')).to_contain_text('crew reset')


def test_renaming_a_profile_changes_it_in_place(page, arena):
    rid = configured_room(arena, models=('alpha', 'beta'), config={'reply_limit': 0})
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(arena.url + '/?room=' + rid)
    page.locator('#roomSetupToggle').click()
    before = arena.get('/api/profiles').json()['profiles']
    page.get_by_role('button', name='Edit @alpha').click()
    page.locator('#openProfilePage').click()
    expect(page.get_by_role('dialog', name='Edit alpha')).to_be_visible()
    page.get_by_label('Profile name', exact=True).fill('alpha-renamed')
    page.locator('#rpSave').click()
    expect(page.locator('#roomPeople')).to_contain_text('alpha-renamed')
    after = arena.get('/api/profiles').json()['profiles']
    names = [p['name'] for p in after]
    assert 'alpha-renamed' in names and 'alpha' not in names
    assert {p['id'] for p in after} == {p['id'] for p in before}


def test_clear_conversation_and_slash_new_or_clear_in_chat_and_room(page, arena):
    fresh(page)
    generate(page, 'First chat turn')
    finished(page)
    expect(page.locator('.msg.user')).to_have_count(1)
    page.locator('#prompt').fill('/clear')
    page.locator('#send').click()
    expect(page.locator('.msg.user')).to_have_count(0)

    rid = configured_room(arena, models=('alpha', 'beta'), config={'reply_limit': 0})
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(arena.url + '/?room=' + rid)
    room_prompt = page.get_by_label('Room message', exact=True)
    room_prompt.fill('@alpha hello room')
    page.locator('#roomSend').click()
    expect(page.locator('#roomThread .room-message')).to_have_count(2, timeout=10000)
    page.locator('#moreMenuToggle').click()
    page.locator('#roomMenuClear').click()
    question = page.get_by_role('alertdialog', name='Clear all messages?')
    question.get_by_role('button', name='Cancel').click()
    expect(page.locator('#roomThread .room-message')).to_have_count(2)  # it asks first
    room_prompt.fill('/clear')
    page.locator('#roomSend').click()
    question.get_by_role('button', name='Clear messages').click()
    expect(page.locator('#roomThread .room-message')).to_have_count(0)
    expect(page.locator('#roomMembers')).to_contain_text('@alpha')

    room_prompt.fill('@alpha second room')
    page.locator('#roomSend').click()
    expect(page.locator('#roomThread .room-message')).to_have_count(2, timeout=10000)
    room_prompt.fill('/new')
    page.locator('#roomSend').click()
    page.get_by_role('dialog', name='New room').get_by_role('button', name='Create room').click()
    expect(page.locator('#roomThread .room-message')).to_have_count(0)
    assert len(arena.get('/api/rooms').json()['rooms']) >= 2


def test_rename_participant_username_and_role_without_mutating_shared_profile(page, arena):
    rid = configured_room(arena, models=('alpha', 'beta'), config={'reply_limit': 0})
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(arena.url + '/?room=' + rid)
    page.locator('#roomSetupToggle').click()
    page.get_by_role('button', name='Edit @alpha').click()

    dialog = page.get_by_role('dialog', name='Edit @alpha')
    name = dialog.get_by_label('Name', exact=True)
    expect(name).to_have_value('alpha')
    for wrong, reason in (('beta', '@beta is already in this room'), ('all', 'has a meaning of its own'), ('!!', 'Enter a name')):
        name.fill(wrong)
        dialog.get_by_role('button', name='Save', exact=True).click()
        expect(dialog.get_by_role('alert')).to_contain_text(reason)
    name.fill('Planner')
    expect(dialog).to_contain_text('Write @planner in a message to ask this person.')
    dialog.get_by_label('Role (optional)').fill('skeptic')
    dialog.get_by_role('button', name='Save', exact=True).click()
    expect(dialog).to_have_count(0)
    expect(page.locator('#roomMembers')).to_contain_text('@planner')
    expect(page.locator('#roomMembers')).not_to_contain_text('@alpha')
    expect(page.locator('#roomPeople')).to_contain_text('@planner · skeptic')

    profile_names = [p['name'] for p in arena.get('/api/profiles').json()['profiles']]
    assert 'alpha' in profile_names and 'planner' not in profile_names

    page.get_by_role('button', name='Edit @planner').click()
    page.get_by_role('dialog', name='Edit @planner').get_by_role('button', name='Remove', exact=True).click()
    page.get_by_role('alertdialog').get_by_role('button', name='Remove').click()
    expect(page.locator('#personDialog')).to_have_count(0)
    expect(page.locator('#roomMembers')).not_to_contain_text('@planner')
    expect(page.locator('#roomMembers')).to_contain_text('@beta')


def test_adaptive_blind_synthesis_loop_toggle_and_reveal_candidate_ids(page, arena):
    rid = configured_room(arena, models=('alpha', 'beta'), config={'reply_limit': 0})
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(arena.url + '/?room=' + rid)

    toggle = page.locator('#roomLoopToggle')
    expect(toggle).to_have_attribute('aria-checked', 'false')
    page.locator('#roomPlus').click()
    toggle.click()
    expect(toggle).to_have_attribute('aria-checked', 'true')
    expect(page.locator('#roomSummary')).to_contain_text('draft and improve')
    page.keyboard.press('Escape')

    prompt = page.get_by_label('Room message', exact=True)
    prompt.fill('Evaluate option A vs option B')
    page.locator('#roomSend').click()

    summary_card = page.locator('#roomThread .room-message[data-kind="synth_summary"]')
    expect(summary_card).to_be_visible(timeout=15000)
    expect(summary_card).to_contain_text('2 separate drafts')
    reveal = summary_card.get_by_role('button', name='Show who wrote what', exact=True)
    expect(reveal).to_be_visible()
    reveal.click()
    expect(summary_card.locator('.synth-reveal-table')).to_be_visible()
    expect(summary_card.locator('.synth-reveal-table')).to_contain_text('Candidate 1')
    expect(summary_card.locator('.synth-reveal-table')).to_contain_text('@alpha')
    expect(summary_card.locator('.synth-reveal-table')).to_contain_text('@beta')

    # Persists across page reload
    page.reload()
    reloaded = page.locator('#roomThread .room-message[data-kind="synth_summary"]')
    expect(reloaded).to_be_visible(timeout=10000)
    expect(page.locator('#roomLoopToggle')).to_have_attribute('aria-checked', 'true')

    # The speed is for Expert controls only, like the speed of every other answer.
    speed = reloaded.get_by_text('tokens/s')
    expect(speed).to_be_visible()
    page.evaluate("document.body.classList.add('easy')")
    expect(speed).to_be_hidden()
    expect(reloaded).to_contain_text('2 separate drafts')


def test_room_profile_can_enable_web_search_and_plugins(page, arena):
    rid = configured_room(arena, models=('alpha',), config={'reply_limit': 0})
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.goto(arena.url + '/?room=' + rid)
    page.locator('#roomSetupToggle').click()
    page.get_by_role('button', name='Edit @alpha').click()
    page.locator('#openProfilePage').click()

    web_cb = page.locator('#rpToolsList input[value="web_search"]')
    expect(web_cb).to_be_visible()
    expect(web_cb).not_to_be_checked()
    web_cb.check()
    page.locator('#rpSave').click()
    expect(page.locator('#profilePage')).to_have_count(0)

    expect(page.locator('#roomPeople')).to_contain_text('Web search')
    profiles = arena.get('/api/profiles').json()['profiles']
    alpha = next(p for p in profiles if p['name'] == 'alpha')
    assert 'web_search' in alpha['tools']
