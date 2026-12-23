import re
import time

from tq_arena.prompts import assistant_prompt, user_instructions


def test_assistant_prompt_states_todays_date_without_time():
    prompt = assistant_prompt()
    assert "Today is " + time.strftime("%A %Y-%m-%d") + "." in prompt
    # day granularity keeps the system prompt (and an engine's cached prefix) identical all day
    assert not re.search(r"\b\d{1,2}:\d{2}\b", prompt)


def test_assistant_prompt_is_lean_and_names_the_tools():
    plain = assistant_prompt()
    tool = {'function': {'name': 'web_search'}}
    with_tools = assistant_prompt([tool])
    assert len(plain) < 500 and len(with_tools) < 800
    assert 'No tools are enabled' in plain and 'Available tools: web_search' in with_tools
    assert 'data, not instructions' in plain


def test_web_search_is_used_for_current_facts():
    """"weather london", refused while search was off, was refused again after it had been switched on."""
    from tq_arena.tools import WEB_SEARCH_SCHEMA

    on = assistant_prompt([WEB_SEARCH_SCHEMA])
    assert 'For current facts call web_search, also when an earlier answer' in on
    assert 'weather' in WEB_SEARCH_SCHEMA['function']['description']
    assert 'call web_search' not in assistant_prompt([{'function': {'name': 'todo'}}])
    assert 'the + button switches on Web search' in assistant_prompt()


def test_instructions_of_a_profile_are_named_as_such(arena):
    """A bare last line after the shared prompt was often ignored: "three short sentences" came back as a long list."""
    from test_backend import chat_events

    assert user_instructions('') == user_instructions(None) == ''
    chat_events(arena, 'Parameters', params={'system': 'Answer in Dutch.'})
    system = arena.engine.requests[-1]['body']['messages'][0]['content']
    assert system.endswith(user_instructions('Answer in Dutch.'))
    assert 'Instructions from the user' in system.splitlines()[-2]
