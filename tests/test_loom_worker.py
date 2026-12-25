import asyncio
import pytest
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

from tq_arena.loom_runner import ModelAgents


@pytest.mark.parametrize('budget,max_tokens,expected_web', [
    ({}, 1024, False),
    ({'tokens': 400, 'tier': 0}, 400, False),
    ({'tokens': 2048, 'tier': 1}, 2048, True),
])
@pytest.mark.parametrize('supports_thinking', [False, True])
def test_worker_tool_allowlist_and_completion_budget(budget, max_tokens, expected_web, supports_thinking):
    from tq_arena.loom import LoomError

    async def check():
        @asynccontextmanager
        async def slot(*args):
            yield

        requests = []

        async def stream(client, engine, body, start, state, **kwargs):
            requests.append((body['max_tokens'], list(body['messages'])))
            assert body['seed'] == 7
            assert body['temperature'] == 0
            thinking = body.get('chat_template_kwargs')
            assert thinking == ({'enable_thinking': False} if supports_thinking else None)
            assert any(t['function']['name'] == 'web_extract' for t in body['tools']) is expected_web
            if len(requests) == 1:
                if budget:
                    brief = json.loads(body['messages'][1]['content'])['my_open_tasks'][0]
                    assert (brief['description'], brief['commit']) == ('Check the live result', 'abcdef')
                state['tool_calls'] = [
                    {'id': 'blocked', 'name': 'create_task', 'arguments': '{}'},
                    {'id': 'allowed', 'name': 'list_tasks', 'arguments': '{}'},
                ]
                state['usage'] = {'completion_tokens': 100}
            yield 'data: ' + json.dumps({'type': 'content', 'text': 'fixture'})

        cards = [{'id': 'task', 'owner': 'w', 'state': 'building', 'worker_budget': budget, 'description': 'Check the live result', 'commit': 'abcdef'}] if budget else []
        records = {}
        store = SimpleNamespace(
            control_list=lambda *_: cards,
            control_get=lambda bucket, key: records.get((bucket, key), {}).copy(),
            control_put=lambda bucket, key, value: records.update({(bucket, key): value.copy()}),
        )
        server = SimpleNamespace(
            get_store=lambda: store,
            load_profiles=lambda: [{'id': 'local', 'engine': 'e', 'model': 'm',
                                    'params': {'temperature': 0, 'seed': 7, 'thinking': False}}],
            _capabilities=AsyncMock(return_value={'thinking': supports_thinking}),
            load_config=lambda: {'engines': [{'id': 'e', 'kind': 'tqllm', 'base_url': 'http://127.0.0.1:8086/v1'}]},
            rooms_manager=SimpleNamespace(admission=SimpleNamespace(slot=slot)),
            _stream_once=stream,
        )
        loom = SimpleNamespace(
            inbox=lambda _: {'events': [{'id': 1, 'task_id': 'task'}]},
            call=AsyncMock(side_effect=LoomError('Choose a valid status', 409)),
            store=lambda: store,
            card=lambda _: cards[0],
        )
        worker = ModelAgents(server, loom)
        worker.record = lambda _: {'profile_id': 'local', 'digest': 'fixture'}
        notes = []
        worker.note = lambda _, note: notes.append(note)
        await worker.turn('w')
        assert notes[-1] == ('stopped: task needs a next action' if budget else 'idle')
        loom.call.assert_awaited_once_with(worker.record('w'), 'list_tasks', {})
        assert [r[0] for r in requests] == [max_tokens, max_tokens - 100]
        assert json.loads(requests[-1][1][-2]['content']) == {'error': 'ValueError'}
        assert json.loads(requests[-1][1][-1]['content']) == {'error': 'Choose a valid status', 'status': 409}
        if budget:
            usage = records['loom_worker_usage', 'task']
            assert usage['steps'] == 2 and usage['tokens'] == max_tokens
            assert 0 < usage['seconds'] < 180
            restarted = ModelAgents(server, loom)
            restarted.record = worker.record
            restarted.note = lambda *_: None
            await restarted.turn('w')
            assert len(requests) == 2, 'a fresh worker must honor the task ledger'

    asyncio.run(check())


def test_worker_stop_cancels_pending_turn_and_followup():
    async def check():
        worker = ModelAgents(None, None)
        notes = []
        worker.note = lambda name, text: notes.append((name, text))
        active = asyncio.Event()

        async def held(_):
            active.set()
            await asyncio.Event().wait()

        worker.turn = held
        worker.wake('w')
        await active.wait()
        worker.wake('w')
        worker.active_tasks['w'] = {'task'}
        assert worker.stop_task('other') == 0
        assert worker.stop_task('task') == 1
        await asyncio.gather(worker.running['w'], return_exceptions=True)
        assert worker.running['w'].cancelled()
        assert 'w' not in worker.again
        assert notes == [('w', 'stopped by owner')]

    asyncio.run(check())


def test_task_budget_is_bounded():
    from tq_arena.loom import LoomError, new_card

    card = new_card('room', {'worker_budget': {'steps': 2, 'tier': 0}}, 'human')
    assert card['worker_budget'] == {'steps': 2, 'tier': 0, 'tokens': 1024, 'seconds': 180}
    highest = {'steps': 32, 'tokens': 16384, 'seconds': 900}
    assert new_card('room', {'worker_budget': highest}, 'human')['worker_budget'] == {**highest, 'tier': 1}
    for budget in ({'tier': 4}, {'seconds': 0}, {'tokens': True}, *({key: value + 1} for key, value in highest.items())):
        with pytest.raises(LoomError):
            new_card('room', {'worker_budget': budget}, 'human')


@pytest.mark.parametrize('budget,left,read_back', [
    ({}, 180, 4_000),  # the defaults: as before
    ({'seconds': 900, 'tokens': 16384}, 900, 30_000),
])
def test_a_long_page_has_time_and_can_be_read_again(budget, left, read_back):
    """A task that was sent back: the agent reads its own page whole, and the limit of the turn is the limit of the task."""
    async def check():
        @asynccontextmanager
        async def slot(*args):
            yield

        seen, clock = [], []

        async def stream(client, engine, body, start, state, **kwargs):
            clock.append(worker.clocks['w'].when() - asyncio.get_running_loop().time())
            seen.append(list(body['messages']))
            state['tool_calls'] = [{'id': name, 'name': name, 'arguments': '{}'} for name in ('list_task_comments', 'get_task')] if len(seen) == 1 else []
            state['usage'] = {'completion_tokens': 10}
            yield 'data: ' + json.dumps({'type': 'content', 'text': 'fixture'})

        card = {'id': 'task', 'owner': 'w', 'state': 'building', 'worker_budget': budget}
        records = {}
        store = SimpleNamespace(
            control_list=lambda *_: [card],
            control_get=lambda bucket, key: records.get((bucket, key), {}).copy(),
            control_put=lambda bucket, key, value: records.update({(bucket, key): value.copy()}),
        )
        server = SimpleNamespace(
            get_store=lambda: store,
            load_profiles=lambda: [{'id': 'local', 'engine': 'e', 'model': 'm', 'params': {}}],
            load_config=lambda: {'engines': [{'id': 'e', 'kind': 'tqllm', 'base_url': 'http://127.0.0.1:8086/v1'}]},
            rooms_manager=SimpleNamespace(admission=SimpleNamespace(slot=slot)),
            _stream_once=stream,
        )
        loom = SimpleNamespace(
            inbox=lambda _: {'events': [{'id': 1, 'task_id': 'task'}]},
            call=AsyncMock(return_value={'comments': 'x' * 30_000}),
            store=lambda: store,
            card=lambda _: card,
        )
        worker = ModelAgents(server, loom)
        worker.record = lambda _: {'profile_id': 'local', 'digest': 'fixture'}
        worker.note = lambda *_: None
        await worker.turns('w')
        assert clock[0] == pytest.approx(left, abs=2)
        page, brief = (message['content'] for message in seen[1][-2:])
        assert len(page) >= read_back and len(brief) == 4_000
        assert worker.clocks == {}

    asyncio.run(check())
