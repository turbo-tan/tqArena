import pytest
from playwright.sync_api import expect
from conftest import go
from workspace_browser_check import check_workspace
pytestmark=[pytest.mark.e2e,pytest.mark.critical]


def test_workspace_end_to_end(page,arena):
    check_workspace(page,arena.url)


def test_project_memory_mobile_controls(page, arena):
    page.set_viewport_size({'width': 390, 'height': 840})
    page.goto(arena.url)
    go(page, 'library')
    page.get_by_role('tab', name='Memory').click()
    page.get_by_role('button', name='Choose').click()
    picker = page.get_by_role('dialog', name='Choose from the Library')
    picker.get_by_role('switch', name='Use my memory').check()
    picker.get_by_label('Project of the memory').fill('reef')
    picker.get_by_role('button', name='Save', exact=True).click()
    expect(picker).to_be_hidden()
    expect(page.locator('#contextCard')).to_contain_text('memory of reef')
    page.get_by_role('button', name='Add a memory').click()
    dialog = page.get_by_role('dialog', name='Add a memory')
    dialog.get_by_label('What to remember').fill('The reef backdrop is violet.')
    dialog.get_by_label('Project').fill('reef')
    dialog.get_by_role('button', name='Save').click()
    expect(page.locator('#memoryList article')).to_have_count(1)
    expect(page.locator('#memoryList')).to_contain_text('The reef backdrop is violet.')
    assert arena.get('/api/workspace/memories').json()['items'][0]['project'] == 'reef'


@pytest.mark.parametrize('room_mode', [False, True])
def test_choose_knowledge_and_open_passage_on_mobile(page, arena, room_mode):
    from test_room_tools import room_with_profile

    collection = arena.post('/api/knowledge', {'name': 'Fleet field guide'}).json()
    excerpt = 'The observatory door code is opal-tower. <script>Example only.</script>'
    assert arena.post(f"/api/knowledge/{collection['id']}/documents", {
        'title': 'Door maintenance', 'text': excerpt,
    }).status_code == 201
    page.set_viewport_size({'width': 390, 'height': 844})
    if room_mode:
        rid = room_with_profile(arena, [])
        page.add_init_script(f"localStorage.setItem('tqa.room.id', '{rid}'); localStorage.setItem('tqa.room.mode', 'true');")
    page.goto(arena.url)
    page.locator('#roomPlus' if room_mode else '#toolMenuToggle').click()
    page.get_by_role('menuitem', name='Choose from the Library' if room_mode else 'Saved knowledge').click()
    picker = page.get_by_role('dialog', name='Choose from the Library')
    picker.get_by_role('checkbox', name='Fleet field guide', exact=True).check()
    picker.get_by_role('button', name='Save', exact=True).click()
    expect(picker).to_be_hidden()
    prompt = 'CITE_KNOWLEDGE What is the observatory door code?'
    page.locator('#roomPrompt' if room_mode else '#prompt').fill(('@reviewer ' if room_mode else '') + prompt)
    page.locator('#roomSend' if room_mode else '#send').click()
    page.get_by_role('link', name='K1', exact=True).click()
    passage = page.get_by_role('dialog', name='Door maintenance')
    expect(passage.locator('pre')).to_have_text(excerpt)
    expect(passage.locator('script')).to_have_count(0)
    expect(passage.get_by_text('Passage 1 of 1')).to_be_visible()
    passage.get_by_role('button', name='Close').click()
    expect(passage).to_be_hidden()
