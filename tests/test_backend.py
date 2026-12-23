"""HTTP integration gates. Controlled fixture timings are not model benchmarks."""
import json
import time
import uuid

import httpx
import pytest


def chat_events(arena, prompt, **extra):
    if 'attachments' in extra:
        extra['attachment_ids'] = extra.pop('attachments')
    body = {'engine_id': 'fixture', 'model': 'fixture-model', 'messages': [{'role': 'user', 'content': prompt}], 'params': {}, 'tools': [], 'session_id': 'session-' + uuid.uuid4().hex, 'pane': 0, 'pane_id': 'pane-stable', 'request_id': uuid.uuid4().hex, **extra}
    events = []
    with httpx.stream('POST', arena.url + '/api/chat', json=body, timeout=20) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if line.startswith('data:'):
                events.append(json.loads(line[5:]))
                if events[-1]['type'] == 'done':
                    # This request deliberately reads before consuming/closing the stream.
                    saved = arena.get('/api/sessions/' + body['session_id'])
                    assert saved.status_code == 200, 'done must follow durable persistence'
                    assert saved.json()['panes'][0]['history'][-1]['role'] == 'assistant'
    return body, events


def final(events):
    return next(e for e in reversed(events) if e['type'] == 'done')


@pytest.mark.parametrize('prompt', ['UTF8 REASON INLINE', 'INCOMPLETE_THINK'])
def test_fragmented_utf8_reasoning_and_buffer_flush(arena, prompt):
    _, events = chat_events(arena, prompt)
    text = ''.join(e['text'] for e in events if e['type'] == 'content')
    if 'UTF8' in prompt:
        assert '\u2603' in text and '\u4f60\u597d' in text
        thought = ''.join(e['text'] for e in events if e['type'] == 'reasoning')
        assert 'Private thought' in thought and 'Fixture reasoning' in thought
        assert '<think>' not in text
    else:
        assert text.endswith('<thi')
    assert final(events).get('status') == 'completed'


def test_parameters_and_authorization_forward_to_engine(arena, engine):
    _, events = chat_events(arena, 'Parameters', params={'temperature': .2, 'top_p': .7, 'top_k': 12, 'max_tokens': 90, 'seed': 42, 'thinking': False, 'system': 'Only safe text'})
    sent = engine.requests[-1]
    assert sent['authorization'] == 'Bearer fixture-secret'
    for key, value in {'temperature': .2, 'top_p': .7, 'top_k': 12, 'max_tokens': 90, 'seed': 42}.items():
        assert sent['body'][key] == value
    system = sent['body']['messages'][0]
    assert system['role'] == 'system'
    assert system['content'].endswith('\nOnly safe text')
    assert 'No tools are enabled for this turn.' in system['content']
    assert sent['body']['chat_template_kwargs']['enable_thinking'] is False
    assert final(events)['metrics']['source'] == 'engine'


@pytest.mark.parametrize('prompt,source', [('Measured', 'engine'), ('USAGE_ONLY', 'client'), ('NO_USAGE', 'estimated')])
def test_metric_provenance_never_treats_events_as_exact_tokens(arena, prompt, source):
    _, events = chat_events(arena, prompt)
    metrics = final(events)['metrics']
    assert metrics['source'] == source
    assert metrics['event_count'] == len([e for e in events if e['type'] in ('content', 'reasoning')])
    assert isinstance(metrics['provenance'], dict)
    if source == 'estimated':
        assert metrics['completion_tokens'] is None
        assert metrics.get('decode_tps') is None
        assert not metrics['winner_eligible']
    else:
        assert metrics['completion_tokens'] == 24
        if source == 'engine':
            assert metrics['decode_tps'] == pytest.approx(120)
            assert metrics['prefill_tps'] == pytest.approx(400)
            assert metrics['winner_eligible'] is True


def test_errors_are_visible_and_persisted(arena):
    body, events = chat_events(arena, 'HTTP_ERROR')
    assert any(e['type'] == 'error' and '503' in e['message'] for e in events)
    assert final(events)['status'] == 'failed'
    runs = arena.get('/api/runs').json()
    assert runs[0]['error'] and runs[0].get('status') == 'failed'
    session = arena.get('/api/sessions/' + body['session_id']).json()
    assert '503' in session['panes'][0]['history'][-1]['error']
    arena.restart()
    restored = arena.get('/api/sessions/' + body['session_id']).json()
    assert restored['panes'][0]['history'][-1]['error'] == runs[0]['error']
    assert not final(events)['metrics']['winner_eligible']


def test_tool_exchange_survives_history_and_next_turn(arena, engine):
    body, events = chat_events(arena, 'TOOL find sources', tools=['web_search'])
    assert any(e['type'] == 'tool_call' for e in events)
    assert any(e['type'] == 'tool_result' for e in events)
    session = arena.get('/api/sessions/' + body['session_id']).json()
    history = session['panes'][0]['history']
    tool = next(m for m in history if m['role'] == 'tool')
    assert tool['name'] == 'web_search' and tool['ms'] >= 0
    assert any(m.get('tool_calls') for m in history)
    chat_events(arena, 'Follow up', session_id=body['session_id'], pane_id=body['pane_id'])
    assert any(m['role'] == 'tool' for m in engine.requests[-1]['body']['messages'])


@pytest.mark.parametrize('params, searches', [({}, 4), ({'max_tool_rounds': 2}, 2), ({'max_tool_rounds': 10}, 10)])
def test_a_model_that_keeps_searching_still_answers(arena, engine, params, searches):
    """After the last search the model has no tools and is told to answer; it used to end in an error."""
    body, events = chat_events(arena, 'TOOL_AGAIN find feedback STRICT_WIRE', tools=['web_search'], params=params)
    assert final(events)['status'] == 'completed' and not any(e['type'] == 'error' for e in events)
    assert sum(e['type'] == 'tool_result' for e in events) == searches
    last = engine.requests[-1]['body']
    assert 'tools' not in last and 'Write the answer now' in last['messages'][-1]['content']
    history = arena.get('/api/sessions/' + body['session_id']).json()['panes'][0]['history']
    assert history[-1]['content'] and not any('Write the answer now' in (m.get('content') or '') for m in history)


def test_duplicate_request_id_does_not_generate_twice(arena, engine):
    body, _ = chat_events(arena, 'Idempotent request')
    count = len(engine.requests)
    response = arena.post('/api/chat', body)
    assert response.status_code in (200, 409)
    assert len(engine.requests) == count
    session = arena.get('/api/sessions/' + body['session_id']).json()
    assert len(session['panes'][0]['history']) == 2


def test_history_survives_restart_and_supports_search_rename_export(arena):
    body, _ = chat_events(arena, 'Rare history needle')
    sid = body['session_id']
    before = arena.get('/api/sessions/' + sid).json()
    arena.restart()
    assert arena.get('/api/sessions/' + sid).json() == before
    assert any(s['id'] == sid for s in arena.get('/api/sessions?query=Rare%20history').json())
    response = httpx.patch(arena.url + '/api/sessions/' + sid, json={'title': 'Renamed conversation'})
    assert response.status_code == 200
    exported = arena.get('/api/sessions/' + sid + '/export').json()
    assert exported['version'] == 1
    assert 'fixture-secret' not in json.dumps(exported)
    imported = arena.post('/api/sessions/import', exported)
    assert imported.status_code == 200
    restored = imported.json()
    assert restored['id'] != sid
    assert restored['title'] == 'Renamed conversation'
    assert [m['content'] for m in restored['panes'][0]['history']] == [m['content'] for m in before['panes'][0]['history']]


def test_unoffered_tool_cannot_execute(arena):
    _, events = chat_events(arena, 'TOOL malicious unoffered tool', tools=[])
    result = next(e['result'] for e in events if e['type'] == 'tool_result')
    assert 'not offered' in result
    assert 'Mock result' not in result


def test_streamed_engine_error_is_visible(arena):
    _, events = chat_events(arena, 'SSE_ERROR')
    assert any(e['type'] == 'error' and 'Controlled streamed engine error' in e['message'] for e in events)
    assert final(events)['status'] == 'failed'


@pytest.mark.parametrize('params', [{'temperature': -1}, {'top_p': 2}, {'max_tokens': 0}, {'seed': 1.5}, {'top_k': 'large'}, {'max_tool_rounds': 'no'}, {'thinking_budget': -3}])
def test_invalid_parameters_are_rejected_before_calling_engine(arena, engine, params):
    response = arena.post('/api/chat', {'engine_id': 'fixture', 'messages': [{'role': 'user', 'content': 'bad params'}], 'params': params})
    assert response.status_code == 422
    assert engine.requests == []


def test_active_duplicate_and_cancel_are_durable(arena, engine):
    body = {'engine_id': 'fixture', 'model': 'fixture-model', 'messages': [{'role': 'user', 'content': 'SLOW LONG explicit cancel'}], 'session_id': 'cancel-session', 'pane_id': 'cancel-pane', 'pane': 0, 'request_id': 'cancel-request', 'params': {}, 'tools': []}
    events = []
    with httpx.stream('POST', arena.url + '/api/chat', json=body, timeout=20) as response:
        for line in response.iter_lines():
            if not line.startswith('data:'):
                continue
            event = json.loads(line[5:]); events.append(event)
            if event['type'] == 'start':
                run_id = event['run_id']
                duplicate = arena.post('/api/chat', body)
                assert duplicate.status_code == 409
            if event['type'] == 'content':
                arena.post('/api/runs/' + run_id + '/cancel', {}).raise_for_status()
                break
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        run = arena.get('/api/runs/' + run_id).json()
        if run['status'] != 'running':
            break
        time.sleep(.03)
    assert run['status'] == 'stopped'
    assert run['content']
    assert len(engine.requests) == 1
    arena.restart()
    assert arena.get('/api/runs/' + run_id).json()['status'] == 'stopped'
    assert arena.get('/api/sessions/cancel-session').json()['panes'][0]['history'][-1]['content'] == run['content']


def test_disconnect_records_interrupted_partial_turn(arena):
    body = {'engine_id': 'fixture', 'messages': [{'role': 'user', 'content': 'SLOW LONG dropped client'}], 'session_id': 'drop-session', 'pane_id': 'drop-pane', 'params': {}, 'tools': []}
    with httpx.stream('POST', arena.url + '/api/chat', json=body, timeout=20) as response:
        for line in response.iter_lines():
            if line.startswith('data:'):
                event = json.loads(line[5:])
                if event['type'] == 'start':
                    run_id = event['run_id']
                if event['type'] == 'content':
                    break
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        run = arena.get('/api/runs/' + run_id).json()
        if run['status'] != 'running':
            break
        time.sleep(.03)
    assert run['status'] == 'interrupted'
    assert run['content']
    assert run['metrics']['winner_eligible'] is False


def test_abrupt_restart_recovers_checkpointed_partial_assistant(arena):
    body = {'engine_id': 'fixture', 'messages': [{'role': 'user', 'content': 'SLOW LONG abrupt restart'}], 'session_id': 'crash-session', 'pane_id': 'crash-pane', 'params': {}, 'tools': []}
    with httpx.stream('POST', arena.url + '/api/chat', json=body, timeout=20) as response:
        for line in response.iter_lines():
            if line.startswith('data:'):
                event = json.loads(line[5:])
                if event['type'] == 'start':
                    run_id = event['run_id']
                if event['type'] == 'content':
                    time.sleep(.5)
                    arena.process.kill(); arena.process.wait(timeout=3)
                    break
    arena.restart()
    run = arena.get('/api/runs/' + run_id).json()
    assert run['status'] == 'interrupted'
    history = arena.get('/api/sessions/crash-session').json()['panes'][0]['history']
    assert history[-1]['role'] == 'assistant'
    assert 'Line 0' in history[-1]['content']
    assert history[-1]['status'] == 'interrupted'


@pytest.mark.parametrize('stop_at', ['first_call', 'second_call'])
@pytest.mark.parametrize('disconnect', [False, True])
def test_stop_mid_tool_round_keeps_wire_history_valid(arena, engine, stop_at, disconnect):
    config = arena.get('/api/config').json()
    config['web_search'] = {'provider': 'searxng', 'url': engine.url.removesuffix('/v1')}
    httpx.put(arena.url + '/api/config', json=config).raise_for_status()
    sid = 'tools-cancel-' + uuid.uuid4().hex
    body = {'engine_id': 'fixture', 'messages': [{'role': 'user', 'content': 'MULTI_TOOL lookup'}], 'session_id': sid, 'pane_id': 'tool-pane', 'params': {}, 'tools': ['web_search']}
    call_count = 0
    with httpx.stream('POST', arena.url + '/api/chat', json=body, timeout=20) as response:
        for line in response.iter_lines():
            if not line.startswith('data:'):
                continue
            event = json.loads(line[5:])
            if event['type'] == 'start':
                run_id = event['run_id']
            if event['type'] == 'tool_call':
                call_count += 1
                if (stop_at == 'first_call' and call_count == 1) or (stop_at == 'second_call' and call_count == 2):
                    if not disconnect:
                        arena.post('/api/runs/' + run_id + '/cancel', {}).raise_for_status()
                    break
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        run = arena.get('/api/runs/' + run_id).json()
        if run['status'] != 'running':
            break
        time.sleep(.03)
    assert run['status'] in ('stopped', 'interrupted')
    _, followup = chat_events(arena, 'STRICT_WIRE followup after tools', session_id=sid, pane_id='tool-pane')
    assert final(followup)['status'] == 'completed', followup
    assert not any(e['type'] == 'error' for e in followup)


def test_index_is_revalidated_so_updates_show_on_reload(arena):
    response = arena.get('/')
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-cache'


@pytest.mark.parametrize('name,prompt,expected', [
    ('web_extract', 'TOOL extract the linked research note', 'Evidence from the attached public page'),
    ('todo', 'TOOL list pending items\n- [ ] Check inventory', 'Check inventory'),
    ('todo', 'TOOL list completed items\n- [x] Receive parcel', '"done": true'),
    ('memory', 'TOOL recall our checkpoint', 'blue marker'),
    ('memory', 'TOOL look up the earlier checkpoint decision', 'blue marker'),
])
def test_agent_tool_turn(arena, engine, name, prompt, expected):
    body, _ = chat_events(arena, 'The checkpoint uses a blue marker')
    _, events = chat_events(arena, prompt, session_id=body['session_id'], tools=[name])
    assert [e['name'] for e in events if e['type'] == 'tool_call'] == [name]
    result, = [e['result'] for e in events if e['type'] == 'tool_result']
    assert expected in result
    sent = engine.requests[-1]['body']['messages']
    assert 'run independent calls together' in sent[0]['content']
    assert sent[-1]['role'] == 'tool' and sent[-1]['content'] == result


def test_engine_timing_breakdown_requires_complete_measurements():
    import time
    from tq_arena.server import _metrics
    def measure(timings):
        return _metrics(time.perf_counter(), {"n_deltas": 0, "t_first": None},
                        {}, timings, len(timings), "completed")
    metrics = measure([{"queue_ms": 2, "load_ms": 100}, {"queue_ms": 3, "load_ms": 0}])
    assert metrics["queue_ms"] == 5 and metrics["load_ms"] == 100
    assert metrics["provenance"]["queue_ms"] == "engine_timing"
    partial = measure([{"queue_ms": 10, "load_ms": -1}, {"load_ms": 3}])
    assert "queue_ms" not in partial and "load_ms" not in partial
