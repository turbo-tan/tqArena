"""Saved run details, authorized hardware probes and reviewable project memory."""
import httpx
import pytest
from playwright.sync_api import expect

from test_backend import chat_events, final
from test_modes_e2e import fresh


def seed_sources(arena):
    collection = arena.post('/api/knowledge', {'name': 'Model evaluation'}).json()
    excerpt = 'The test document describes an opal observatory. <script>Literal source text.</script>'
    response = arena.post(f"/api/knowledge/{collection['id']}/documents", {
        'title': 'Evaluation brief', 'text': excerpt,
    })
    assert response.status_code == 201, response.text
    return collection, excerpt


def test_run_evidence_survives_restart_and_memory_requires_approval(arena):
    collection, excerpt = seed_sources(arena)
    sid = 'evidence-regression'
    assert arena.put('/api/workspace/bindings/chat:' + sid, {
        'collection_ids': [collection['id']], 'memory_project': 'evaluation', 'use_memory': True,
    }).status_code == 200
    prompt = 'Describe the opal observatory.'
    body, events = chat_events(arena, prompt, session_id=sid)
    rid = final(events)['run_id']
    assert final(events)['history'][-1]['evidence_run_id'] == rid
    assert 'sources' not in arena.get('/api/runs/' + rid).json()
    record = arena.get('/api/runs/' + rid + '?include_sources=true').json()
    assert record['evidence']['model'] == 'fixture-model'
    assert record['evidence']['connection']['endpoint'].startswith('The tqArena computer (127.0.0.1:')
    assert record['evidence']['knowledge_passages'] == 1
    assert record['sources'][0]['text'] == excerpt
    assert record['evidence']['memories'] == 0
    assert record['metrics']['provenance']['prefill_tps'] == 'engine_timing'

    endpoint = '/api/workspace/memory-approvals'
    source = {key: body[key] for key in ('session_id', 'pane_id')}
    source['message_id'] = next(event['user_message_id'] for event in events if event['type'] == 'start')
    approval = source | {'project': 'evaluation', 'content': prompt}
    assert arena.get('/api/workspace/memories').json()['items'] == []
    assert arena.post(endpoint, approval | {'session_id': 'unknown'}).status_code == 404
    response = arena.post(endpoint, approval)
    assert response.status_code == 201, response.text
    assert response.json()['source'] == source
    assert arena.post(endpoint, approval).json()['id'] == response.json()['id']
    assert len(arena.get('/api/workspace/memories').json()['items']) == 1

    arena.restart()
    assert arena.get('/api/runs/' + rid).json()['evidence'] == record['evidence']
    assert arena.get('/api/runs/' + rid + '?include_sources=true').json()['sources'][0]['text'] == excerpt
    assert arena.get('/api/workspace/memories').json()['items'][0]['project'] == 'evaluation'



def test_hardware_uses_the_saved_connection_and_returns_only_sensors(arena, engine):
    path = '/api/engines/fixture/hardware'
    assert arena.get(path).json() == {'hardware': None}
    config = arena.get('/api/config').json()
    config['engines'][0]['kind'] = 'tqllm'
    assert arena.put('/api/config', config).status_code == 200
    result = arena.get(path).json()
    assert result == {'hardware': {
        'device_name': 'Fixture GPU', 'sample_age_ms': 45,
        'gpu_total_bytes': 17179869184, 'gpu_used_bytes': 4294967296,
        'ram_total_bytes': 34359738368, 'gpu_celsius': 41,
    }}
    assert engine.requests == []
    assert arena.get('/api/engines/unknown/hardware').status_code == 404


def test_promote_chat_to_room_carries_history_bindings_and_renames(arena):
    collection, _ = seed_sources(arena)
    sid = 'promote-session'
    assert arena.put('/api/workspace/bindings/chat:' + sid, {
        'collection_ids': [collection['id']], 'memory_project': 'promo-proj', 'use_memory': True,
    }).status_code == 200
    chat_events(arena, 'Initial chat turn', session_id=sid)

    bad = arena.post('/api/rooms/promote', {'session_id': sid, 'members': [{'engine': 'fixture', 'model': 'fixture-model', 'name': 'Solo'}]})
    assert bad.status_code == 422
    dup = arena.post('/api/rooms/promote', {'session_id': sid, 'members': [
        {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Planner'},
        {'engine': 'fixture', 'model': 'fixture-model', 'name': 'planner'},
    ]})
    assert dup.status_code == 422

    promoted = arena.post('/api/rooms/promote', {
        'session_id': sid,
        'title': 'New chat',
        'members': [
            {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Planner'},
            {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Critic'},
        ],
    })
    assert promoted.status_code == 200, promoted.text
    room = promoted.json()
    rid = room['id']
    assert [p['slug'] for p in room['participants']] == ['critic', 'planner']
    assert len(room['messages']) == 2
    assert room['messages'][0]['kind'] == 'human'
    assert room['messages'][0]['content'] == 'Initial chat turn'
    assert room['messages'][1]['author'] == 'planner'

    binding = arena.get('/api/workspace/bindings/room:' + rid).json()
    assert binding['collection_ids'] == [collection['id']]
    assert binding['memory_project'] == 'promo-proj'
    assert binding['use_memory'] is True

    renamed = httpx.patch(arena.url + '/api/rooms/' + rid, json={'summary': 'KV Quantization Review'}, timeout=10)
    assert renamed.status_code == 200
    assert renamed.json()['summary'] == 'KV Quantization Review'

    listed = arena.get('/api/rooms').json()['rooms']
    entry = next(r for r in listed if r['id'] == rid)
    assert entry['title'] == 'KV Quantization Review'
    assert [p['slug'] for p in entry['participants']] == ['planner', 'critic']

    added = arena.post(f'/api/rooms/{rid}/participants', {
        'engine': 'fixture', 'model': 'fixture-vision', 'name': 'Vision Peer',
    })
    assert added.status_code == 200
    assert any(p['slug'] == 'vision-peer' for p in added.json()['participants'])


def message_action(page, message, name):
    page.locator(message).last.get_by_role('button', name='More for this message').click()
    page.get_by_role('menuitem', name=name, exact=True).click()


@pytest.mark.e2e
@pytest.mark.critical
@pytest.mark.parametrize('width', [390, 1280])
def test_simple_chat_destination_sources_and_approved_memory(page, arena, engine, width):
    collection, excerpt = seed_sources(arena)
    page.set_viewport_size({'width': width, 'height': 844})
    fresh(page)
    chip = page.get_by_role('button', name='Choose model', exact=True)
    chip.click()
    page.get_by_role('menuitem', name='Where my messages go').click()
    details = page.get_by_role('dialog', name='Where my messages go')
    expect(details.get_by_text('This computer (127.0.0.1:' + str(engine.server_port) + ')')).to_be_visible()
    expect(details.get_by_text('This message and the chat before it', exact=True)).to_be_visible()
    assert not engine.requests
    details.get_by_role('button', name='Close').click()

    prompt = page.get_by_role('textbox', name='Message', exact=True)
    prompt.fill('CITE_KNOWLEDGE Describe the opal observatory.')
    page.get_by_role('button', name='Add files, documents and tools').click()
    page.get_by_role('menuitem', name='Saved knowledge').click()
    picker = page.get_by_role('dialog', name='Choose from the Library')
    picker.get_by_role('checkbox', name=collection['name'], exact=True).check()
    picker.get_by_role('button', name='Save', exact=True).click()
    page.get_by_role('button', name='Send', exact=True).click()
    message_action(page, '.msg.asst', 'Run details')
    details = page.get_by_role('dialog', name='Run details')
    expect(details.get_by_text('Context prepared for the model')).to_be_visible()
    expect(details.get_by_text('First token', exact=True)).to_be_visible()
    expect(details.get_by_text('Reading', exact=True)).to_be_visible()
    expect(details.get_by_text('Writing', exact=True)).to_be_visible()
    details.get_by_role('button', name='Close').click()
    page.get_by_role('button', name='Sources', exact=True).click()
    source = page.get_by_role('dialog', name='Sources included in this run')
    source.get_by_text('Evaluation brief', exact=False).click()
    expect(source.locator('pre')).to_have_text(excerpt)
    expect(source.locator('script')).to_have_count(0)
    source.get_by_role('button', name='Close').click()

    message_action(page, '.msg.user', 'Remember this')
    memory = page.get_by_role('dialog', name='Remember this')
    expect(memory.locator('blockquote')).to_contain_text('opal observatory')
    assert arena.get('/api/workspace/memories').json()['items'] == []
    memory.get_by_label('Project', exact=True).fill('model-evaluation')
    memory.get_by_label('What to remember', exact=True).fill('Check every opal observatory answer against the source.')
    memory.get_by_role('button', name='Save memory').click()
    expect(memory.get_by_role('status')).to_contain_text('Saved to model-evaluation.')
    memory.get_by_role('button', name='Close').click()
    assert arena.get('/api/workspace/memories').json()['items'][0]['project'] == 'model-evaluation'
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.reload()
    message_action(page, '.msg.asst', 'Run details')
    expect(page.get_by_role('dialog', name='Run details').get_by_text('fixture-model', exact=True)).to_be_visible()
