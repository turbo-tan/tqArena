"""Ops on a fresh install: no machines, and the board says how to add one."""
import pytest
from playwright.sync_api import expect


@pytest.fixture
def ops_on(monkeypatch):
    monkeypatch.setenv('TQ_ARENA_OPS', '1')
    monkeypatch.delenv('TQ_ARENA_OPS_SEED', raising=False)


def test_fresh_board_is_empty_and_add_machine_works(ops_on, arena):
    assert arena.get('/api/schedule').json()['slots'] == []
    assert 'No machines yet: add one.' in arena.get('/ops/slots').text
    assert arena.post('/api/machines', {'name': 'gpu box'}).status_code == 400
    assert arena.post('/api/machines', {'name': 'box-1', 'desc': '3090 box'}).status_code == 201
    assert arena.post('/api/machines', {'name': 'box-1'}).status_code == 409
    assert [r['machine'] for r in arena.get('/api/schedule').json()['slots']] == ['box-1', 'box-1']


@pytest.mark.e2e
@pytest.mark.critical
def test_board_page_adds_the_first_machine(ops_on, page, arena):
    page.goto(arena.url + '/ops/slots')
    expect(page.locator('#empty')).to_contain_text('No machines yet: add one.')
    page.get_by_role('button', name='Add a machine').click()
    page.get_by_label('Machine name').fill('box-1')
    page.get_by_label('Description').fill('GB10 box')
    page.get_by_role('button', name='Add machine').click()
    expect(page.locator('table').first).to_contain_text('box-1')
    expect(page.locator('#empty')).to_have_count(0)
