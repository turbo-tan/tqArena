"""The dots of the tasks page: who listens, who answers; and an answer that arrives while the owner types."""
import re

import pytest
from playwright.sync_api import expect

from test_loom import agent
from test_presence import say, wait_call

pytestmark = pytest.mark.e2e


def test_the_dot_blinks_until_the_answer_is_there(page, arena):
    key = agent(arena, 'dora')['key']
    page.goto(arena.url + '/loom#chats')
    page.get_by_role('button', name='@dora').click()
    box = page.get_by_role('textbox', name='Message to @dora')
    box.fill('Hello')
    box.press('Shift+Enter')
    box.press_sequentially('Dora')
    expect(box).to_have_value('Hello\nDora')
    box.press('Enter')
    line = page.locator('.presence')
    expect(line).to_contain_text('@dora has never connected')
    expect(line).to_contain_text('Your message waits')
    wait_call(arena, key, 5)
    expect(line).to_contain_text('@dora is answering')
    expect(line.locator('.dot')).to_have_class(re.compile('run'))
    expect(page.locator('.chatlist [data-agent=dora] .dot')).to_have_class(re.compile('run'))
    box = page.get_by_role('textbox', name='Message to @dora')
    box.click()
    box.press_sequentially('My next line')
    say(arena, key, 'send_message', {'body': 'Hello to you'})
    expect(page.locator('.messages')).to_contain_text('Hello to you')
    expect(line).to_contain_text(re.compile('@dora is (listening|working)'))
    looks = page.locator('.messages .msg').evaluate_all('rows => rows.map(r => getComputedStyle(r).getPropertyValue("--who"))')
    assert len(set(looks)) == 2  # mine and the agent's
    expect(box).to_have_value('My next line')


def test_the_setup_ends_with_a_real_answer(page, arena):
    page.goto(arena.url + '/loom#agents')
    page.get_by_role('button', name='Add an agent').first.click()
    page.get_by_role('radio', name='Codex').click()
    expect(page.get_by_role('radio', name='Codex')).to_have_attribute('aria-checked', 'true')
    page.get_by_role('textbox', name='Agent name').fill('tester')
    with page.expect_response('**/api/loom/agents') as made:
        page.get_by_role('button', name='Create connect line').click()
    key = made.value.json()['key']
    expect(page.locator('.wizard pre')).to_contain_text('--setup codex --name tester')
    say(arena, key, 'get_inbox', {})
    page.get_by_role('button', name='Send a test message').click()
    wait_call(arena, key, 5)
    say(arena, key, 'send_message', {'body': 'I hear you'})
    expect(page.locator('.wizard')).to_contain_text('@tester answered: I hear you')
