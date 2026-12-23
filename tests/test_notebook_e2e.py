"""Notebook page in a real browser: demo runs (table + chart), ask -> diff -> accept and run, sidebar link."""
import json
import os
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

pytestmark = [pytest.mark.e2e]


def open_demo(page, arena):
    page.goto(arena.url + '/notebook')
    page.get_by_role('link', name='Demo: sales by region').click()
    expect(page.locator('#title')).to_have_text('Demo: sales by region')


def choose(page, item):
    page.get_by_role('button', name='Notebook menu').click()
    page.locator('.menu:popover-open button').filter(has_text=item).click()


def test_notebook_page_demo_ask_accept_run(page, arena):
    config = arena.get('/api/config').json()
    config['engines'] = [e for e in config['engines'] if e['id'] == 'fixture'] + [
        {'id': 'chat', 'name': 'Mock chat', 'kind': 'test', 'base_url': 'mock', 'model': 'mock-tqllm'}]
    assert arena.put('/api/config', config).status_code == 200
    page.locator('#sidebarNotebooks').click()
    expect(page.frame_locator('#notebookFrame').get_by_role('link', name='Demo: sales by region')).to_be_visible()
    open_demo(page, arena)
    page.locator('#runAll').click()
    expect(page.locator('#notice')).to_have_text('All cells ran.', timeout=60000)
    cells = page.locator('.cell')
    expect(cells.nth(1).locator('.outputs table')).to_be_visible()
    expect(cells.nth(3).locator('.outputs img')).to_be_visible()
    expect(page.locator('#kernelState')).to_have_text('Ready')

    choose(page, 'Mock chat')
    page.locator('.add-row [data-add=code]').click()
    expect(page.locator('.cell')).to_have_count(6)
    last = page.locator('.cell').last
    last.get_by_role('button', name='Ask', exact=True).click()
    expect(last.get_by_label('Change this cell or explain it')).to_be_focused()
    last.get_by_label('Change this cell or explain it').fill('bar chart of the sales')
    last.get_by_role('button', name='Write it').click()
    proposal = page.locator('.proposal')
    expect(proposal.locator('.diff')).to_contain_text("plot(kind='bar')")
    expect(page.locator('.cell').last.locator('.history summary')).to_have_text('Questions and answers (1)')
    proposal.get_by_role('button', name='Use and run').click()
    expect(page.locator('.cell').last.locator('.outputs img')).to_be_visible(timeout=30000)
    expect(page.locator('.cell').last.locator('textarea')).to_have_value(
        "import matplotlib.pyplot as plt\nsales.plot(kind='bar')\nplt.show()\n")
    out = Path(os.environ.get('ARENA_TEST_ARTIFACTS', 'test-results'))
    out.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(out / 'notebook.png'), full_page=True)
    choose(page, 'Turn off')
    expect(page.locator('#kernelState')).to_have_text('Stopped')


def test_notebook_image_cell_files_and_export_pdf(page, arena):
    config = arena.get('/api/config').json()
    config['image_engine'] = 'fixture'
    assert arena.put('/api/config', config).status_code == 200
    open_demo(page, arena)
    page.locator('.add-row [data-add=code]').click()
    last = page.locator('.cell').last
    last.locator('textarea').fill("cover = image('a red cube', size='512x512')\npdf(cover, '## Cubes', title='Cube report', filename='cubes.pdf')")
    last.get_by_role('button', name='Run', exact=True).click()
    expect(last.locator('.outputs img')).to_be_visible(timeout=60000)
    expect(last.locator('.outputs a[download="cubes.pdf"]')).to_be_visible()
    expect(page.locator('#files summary')).to_have_text('Files (2)')
    with page.expect_download() as info:
        choose(page, 'Export PDF')
    download = info.value
    assert download.suggested_filename == 'Demo_sales_by_region.pdf'
    assert Path(download.path()).read_bytes().startswith(b'%PDF-')
    expect(page.locator('#notice')).to_contain_text('Demo_sales_by_region.pdf is saved')
    expect(page.locator('#files summary')).to_have_text('Files (3)')
    choose(page, 'Turn off')


@pytest.mark.parametrize("upload", [False, True])
def test_sales_report_download(page, arena, upload):
    from pypdf import PdfReader
    page.goto(arena.url + '/notebook')
    if upload:
        page.get_by_role('button', name='Import').click()
        page.get_by_role('menuitem', name='Sales table').click()
        page.locator('#buildReport').click()
        expect(page.get_by_role('dialog').get_by_role('alert')).to_have_text('Choose a CSV file up to 90 KB.')
        page.locator('#salesCsv').set_input_files({
            "name": "demo.csv", "mimeType": "text/csv",
            "buffer": b"region,units,price\nNorth,2,33.00\nWest,6,10"
        })
        page.locator("#buildReport").click()
    else:
        page.locator('#sampleReport').click()
    expect(page.locator('#title')).to_have_text("Revenue by region")
    page.locator('#runAll').click()
    expect(page.get_by_text('Total revenue: 126.00', exact=False).first).to_be_visible(timeout=45000)
    expect(page.locator('.cell img').first).to_be_visible(timeout=45000)
    with page.expect_download() as download:
        choose(page, 'Export PDF')
    reader = PdfReader(download.value.path())
    text = ' '.join(p.extract_text() for p in reader.pages)
    assert 'North 66.00' in text
    assert ('West 60' if upload else 'South 60') in text
    assert '52.4%' in text and 'SHA-256' in text
    assert sum(len(p.images) for p in reader.pages) == 1


def test_notebook_list_new_rename_and_delete(page, arena):
    """All work starts in the list. The page has the same parts as the rest of the app."""
    page.goto(arena.url + '/?view=notebooks')
    frame = page.frame_locator('#notebookFrame')
    frame.get_by_role('button', name='New notebook').click()
    expect(frame.locator('.cell')).to_have_count(1)
    expect(frame.get_by_label('Code of cell 1')).to_be_focused()
    expect(frame.locator('#kernelState')).to_have_text('Stopped')
    frame.get_by_role('button', name='Notebook menu').click()
    frame.get_by_role('menuitem', name='Rename').click()
    frame.get_by_role('dialog').get_by_label('Name').fill('My numbers')
    frame.get_by_role('dialog').get_by_role('button', name='Save').click()
    expect(frame.locator('#title')).to_have_text('My numbers')
    page.reload()  # the open notebook stays open
    expect(frame.locator('#title')).to_have_text('My numbers')
    frame.get_by_role('button', name='All notebooks').click()
    frame.get_by_role('link', name='My numbers').click()
    frame.get_by_role('button', name='Notebook menu').click()
    frame.get_by_role('menuitem', name='Delete notebook').click()
    frame.get_by_role('alertdialog').get_by_role('button', name='Cancel').click()
    assert len(arena.get('/api/notebooks').json()['notebooks']) == 2
    frame.get_by_role('button', name='Notebook menu').click()
    frame.get_by_role('menuitem', name='Delete notebook').click()
    frame.get_by_role('alertdialog').get_by_role('button', name='Delete notebook').click()
    expect(frame.get_by_role('link', name='Demo: sales by region')).to_be_visible()
    expect(frame.get_by_role('link', name='My numbers')).to_have_count(0)


def test_notebook_cell_menu_stop_and_fix(page, arena):
    config = arena.get('/api/config').json()
    config['engines'] = [{'id': 'chat', 'name': 'Mock chat', 'kind': 'test', 'base_url': 'mock', 'model': 'mock-tqllm'}]
    assert arena.put('/api/config', config).status_code == 200
    page.goto(arena.url + '/notebook')
    page.get_by_role('button', name='New notebook').click()
    first = page.locator('.cell').first
    first.locator('textarea').fill('import time\ntime.sleep(60)')
    first.get_by_role('button', name='Run', exact=True).click()
    expect(page.locator('#kernelState')).to_have_text('Running')
    page.locator('#interrupt').click()  # Python is still starting; Stop works then too
    expect(first.locator('.error-box')).to_contain_text('Stopped before the cell ran', timeout=30000)
    first.get_by_role('button', name='Run', exact=True).click()
    page.wait_for_timeout(1500)
    first.get_by_role('button', name='Stop').click()
    expect(first.locator('.error-box')).to_have_text(re.compile('^KeyboardInterrupt: Ask'), timeout=30000)
    expect(page.locator('#kernelState')).to_have_text('Ready')
    expect(page.locator('#interrupt')).to_be_hidden()
    first.get_by_role('button', name='Ask the model to fix it').click()
    proposal = first.get_by_role('group', name='Proposed code')
    expect(proposal).to_be_visible()
    proposal.get_by_role('button', name='Discard').click()
    expect(proposal).to_be_hidden()
    expect(first.locator('textarea')).to_have_value('import time\ntime.sleep(60)')

    def cell_menu(number, item):
        page.get_by_role('button', name=f'More for cell {number}', exact=True).click()
        page.get_by_role('menuitem', name=item).click()
    cell_menu(1, 'Add text below')
    page.get_by_label('Text of cell 2').fill('# A heading')
    page.keyboard.press('Shift+Enter')
    expect(page.locator('.cell').nth(1).get_by_role('heading', name='A heading')).to_be_visible()
    page.locator('.cell').nth(1).get_by_role('button', name='Edit').click()
    expect(page.get_by_label('Text of cell 2')).to_be_focused()
    page.locator('.cell').nth(1).get_by_role('button', name='Done').click()
    cell_menu(2, 'Move up')
    expect(page.locator('.cell').first.get_by_role('heading', name='A heading')).to_be_visible()
    cell_menu(2, 'Clear the output')
    expect(page.locator('.error-box')).to_have_count(0)
    page.get_by_label('Code of cell 2').press('Escape')
    expect(page.locator('.cell').nth(1).get_by_role('button', name='Run', exact=True)).to_be_focused()
    cell_menu(2, 'Change to text')
    expect(page.locator('.cell').nth(1).get_by_role('button', name='Edit')).to_be_visible()
    cell_menu(2, 'Delete')
    page.get_by_role('alertdialog').get_by_role('button', name='Delete cell').click()
    expect(page.locator('.cell')).to_have_count(1)
