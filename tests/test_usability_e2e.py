"""Usability gates over the real Arena backend and disposable HTTP fixtures."""
import pytest
from playwright.sync_api import expect
from conftest import compare_action, go
from test_agora import configured_room

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


def test_dialog_keyboard_focus_is_contained_and_restored(page):
    chip = page.locator('#composerModel')
    chip.click()
    page.locator('#quickBrowse').click()
    dialog = page.locator('#modelPicker')
    expect(dialog).to_be_visible()
    for key in ('Tab', 'Shift+Tab'):
        for _ in range(12):
            page.keyboard.press(key)
            # Past the last control the browser's own buttons come next, never something behind the dialog.
            assert page.evaluate("document.activeElement === document.body || document.activeElement.closest('#modelPicker') !== null")
    page.keyboard.press('Escape')
    expect(dialog).not_to_be_visible()
    expect(chip).to_be_focused()


def test_connection_form_keeps_its_controls_apart_and_returns_focus(page):
    go(page, 'settings', 'connections')
    edit = page.locator('#engList [data-engine="fixture"]').get_by_role('button', name='Edit')
    edit.click()
    form = page.get_by_role('dialog', name='Edit connection')
    form.locator('summary').first.click()
    boxes = form.locator('label.check').evaluate_all('(labels)=>labels.map(el=>{const r=el.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height};})')
    assert len(boxes) >= 3
    for a, b in zip(boxes, boxes[1:]):
        assert abs(a['y'] - b['y']) > 2 or a['x'] + a['width'] + 4 <= b['x'], (a, b)
    form.get_by_role('button', name='Cancel').click()
    expect(form).to_have_count(0)
    expect(edit).to_be_focused()


def test_parameters_escape_closes_and_restores_focus(page):
    page.locator('.cfg').click()
    expect(page.locator('.pop')).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.locator('.pop')).to_have_count(0)
    expect(page.locator('.cfg')).to_be_focused()


def test_room_composition_does_not_submit_and_mobile_controls_align(page, arena):
    rid = configured_room(arena)
    page.goto(arena.url + '/?room=' + rid)
    prompt = page.get_by_label('Room message', exact=True)
    prompt.fill('composing a message')
    prompt.dispatch_event('keydown', {'key':'Enter','ctrlKey':True,'isComposing':True,'bubbles':True})
    expect(prompt).to_have_value('composing a message')
    assert arena.get(f'/api/rooms/{rid}').json()['messages'] == []
    for width in (320,390,768):
        page.set_viewport_size({'width':width,'height':844})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        boxes = [page.locator('#'+id).bounding_box() for id in ('roomPlus','roomSend')]
        assert all(b and b['width']>=44 and b['height']>=44 for b in boxes), boxes
        assert max(b['y'] for b in boxes)-min(b['y'] for b in boxes)<1, boxes


def test_every_visible_button_has_a_name_and_words_are_kept(page):
    """Icons come from data-icon. They are added beside the words, never instead of them."""
    button = page.evaluate('''() => {
        const button = ui.el('button', {icon: 'plus'}, 'Custom plugin action'), only = ui.iconButton('more', 'More for this');
        document.body.append(button, only);
        const seen = {text: button.innerText.trim(), icon: getComputedStyle(button, '::before').maskImage !== 'none', name: only.getAttribute('aria-label')};
        button.remove(); only.remove();
        return seen;
    }''')
    assert button == {'text': 'Custom plugin action', 'icon': True, 'name': 'More for this'}
    for place in ('chat', 'room', 'chats', 'addins', 'settings'):
        go(page, place)
        nameless = page.evaluate('''() => [...document.querySelectorAll('button, a')].filter(b => b.checkVisibility()
            && !(b.getAttribute('aria-label') || b.getAttribute('aria-labelledby') || b.innerText.trim())).map(b => b.outerHTML.slice(0, 120))''')
        assert nameless == [], place


def test_chat_controls_themes_and_mobile_layout(page):
    import os
    from pathlib import Path
    from test_regressions_e2e import generate, finished
    output = Path(os.environ.get('ARENA_TEST_ARTIFACTS','test-results'))
    output.mkdir(parents=True,exist_ok=True)
    errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
    generate(page,'FENCED HTML page');finished(page)
    page.locator('#mClose').click()  # the preview opened by itself; on a phone width it covers the page
    for width in (320,390,768,1280):
        page.set_viewport_size({'width':width,'height':900})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),width
        box=page.locator('#send').bounding_box()
        assert box and box['y']+box['height']<=900,(width,box)
        controls=[page.locator('#'+id).bounding_box() for id in ('toolMenuToggle','send')]
        assert abs(controls[0]['y']-controls[1]['y'])<1,(width,controls)
        for actions in page.locator('.message-actions').all():
            first=actions.locator('button:visible').first.bounding_box();last=actions.locator('button:visible').last.bounding_box();area=actions.bounding_box()
            if actions.evaluate("e=>!!e.closest('.msg.user')"):  # your messages sit on the right, answers on the left
                assert abs(last['x']+last['width']-area['x']-area['width'])<2,(width,last,area)
            else:
                assert abs(first['x']-area['x'])<2,(width,first,area)
        for theme in ('dark','light'):
            go(page, 'settings', 'appearance')
            choice = page.locator(f'#appearancePanel [data-mode={theme}]')
            choice.click()
            expect(choice).to_have_attribute('aria-pressed', 'true')
            expect(page.locator('html')).to_have_attribute('data-theme', theme)
            go(page, 'chat')
            if width in (390,1280):page.screenshot(path=str(output/f'arena-{width}-{theme}.png'),full_page=True)
    assert not errors,errors


@pytest.mark.parametrize('mode,action', [('chat','pane'),('room','new'),('room','pane')])
def test_mobile_new_window_and_session_navigate_to_chat(page, arena, mode, action):
    page.set_viewport_size({'width':390,'height':844})
    if mode == 'room':
        go(page, 'room')
        expect(page.locator('#roomView')).to_be_visible()
    before=page.evaluate('({count:panes.length,session:sessionId})')
    if action == 'pane':
        if mode == 'room':
            go(page, 'chat')
        compare_action(page, '#addPane')
    else:
        page.locator('#sidebarToggle').click()
        page.locator('#sidebarNew').click()
    expect(page.locator('body')).not_to_have_class('room-mode')
    if action == 'pane':
        expect(page.locator('#grid .pane')).to_have_count(before['count']+1)
        assert page.evaluate('activePaneId === panes.at(-1).paneId')
        expect(page.locator('#grid .pane').last).to_be_visible()
    else:
        assert page.evaluate('sessionId') != before['session']
    active=page.evaluate('activePaneId')
    page.reload()
    expect(page.locator('#grid .active-mobile')).to_be_visible()
    assert page.evaluate('activePaneId') == active
    assert not page.evaluate("document.body.classList.contains('room-mode')")
