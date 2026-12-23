"""Per-engine admission (admission.py): unit rules and a real HTTP fixture engine with N slots.

The fixture engine's timings are scripted; they test admission order and concurrency, not model speed.
"""
import asyncio
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from conftest import Arena, ROOT
from tq_arena.admission import EngineAdmission, engine_key


def server_ns(**extra):
    return SimpleNamespace(**extra)


def run(coro):
    return asyncio.run(coro)


ENG = {'id': 'e', 'base_url': 'http://127.0.0.1:9/v1', 'kind': 'openai'}


def test_engine_without_slot_information_takes_one_call_at_a_time():
    adm = EngineAdmission(server_ns())
    running, peak = 0, 0

    async def call(priority):
        nonlocal running, peak
        async with adm.slot(ENG, priority):
            running += 1; peak = max(peak, running)
            await asyncio.sleep(.02)
            running -= 1

    async def scenario():
        await asyncio.gather(*(call(p) for p in ('task', 'interactive', 'background', 'task')))
    run(scenario())
    assert peak == 1 and adm.held == {} and adm.waiters == {}


def test_last_slot_is_kept_for_interactive_work_and_interactive_goes_first():
    eng = dict(ENG, parallel=4)
    adm = EngineAdmission(server_ns())
    order = []

    async def scenario():
        gate = asyncio.Event()
        running = {'task': 0, 'interactive': 0}

        async def call(name, priority):
            async with adm.slot(eng, priority):
                order.append(name)
                running[priority if priority == 'interactive' else 'task'] += 1
                await gate.wait()

        tasks = [asyncio.create_task(call(f't{i}', 'task')) for i in range(5)]
        tasks.append(asyncio.create_task(call('bg', 'background')))
        await asyncio.sleep(.02)
        assert order == ['t0', 't1', 't2'], 'task work leaves the last of 4 slots free'
        tasks.append(asyncio.create_task(call('i0', 'interactive')))
        await asyncio.sleep(.02)
        assert order[-1] == 'i0', 'interactive takes the reserved slot at once'
        tasks.append(asyncio.create_task(call('i1', 'interactive')))
        await asyncio.sleep(.02)
        assert len(order) == 4
        gate.set()
        await asyncio.gather(*tasks)
        # after the first release the waiting interactive call goes before the earlier task and background calls
        assert order[4] == 'i1' and order[-1] == 'bg'
    run(scenario())
    assert adm.held == {} and adm.waiters == {}


def test_chat_panes_count_against_the_engine_but_are_never_queued():
    eng = dict(ENG, parallel=2)
    loop_task = SimpleNamespace(done=lambda: False)
    runs = {'r1': {'engine_key': engine_key(eng), 'task': loop_task}}
    adm = EngineAdmission(server_ns(active_runs=runs))

    async def scenario():
        holder = asyncio.create_task(asyncio.sleep(0))
        entered = []

        async def call():
            async with adm.slot(eng, 'task'):
                entered.append(1)
        waiting = asyncio.create_task(call())
        await asyncio.sleep(.02)
        assert entered == [], 'one chat pane uses the only place task work may take'
        runs.clear()
        adm.poke(engine_key(eng))
        await asyncio.wait_for(waiting, 1)
        assert entered == [1]
        await holder
    run(scenario())


def test_chat_does_not_hold_up_rooms_on_a_one_call_engine():
    runs = {'r1': {'engine_key': engine_key(ENG), 'task': SimpleNamespace(done=lambda: False)}}
    adm = EngineAdmission(server_ns(active_runs=runs))

    async def scenario():
        async with adm.slot(ENG, 'task') as info:
            assert info['capacity'] == 1
    run(asyncio.wait_for(scenario(), 1))


def test_cancelled_waiter_and_cancelled_holder_leave_no_place_behind():
    eng = dict(ENG, parallel=2)
    adm = EngineAdmission(server_ns())

    async def scenario():
        gate = asyncio.Event()

        async def hold():
            async with adm.slot(eng, 'task'):
                await gate.wait()
        first = asyncio.create_task(hold())
        await asyncio.sleep(.01)
        second = asyncio.create_task(hold())
        await asyncio.sleep(.01)
        assert adm.status()[engine_key(eng)]['waiting'] == 1
        second.cancel(); first.cancel()
        await asyncio.gather(first, second, return_exceptions=True)
        assert adm.held == {} and adm.waiters == {}
        # holder cancelled first (a Room Stop): its release must skip the already cancelled waiter
        first = asyncio.create_task(hold())
        await asyncio.sleep(.01)
        second = asyncio.create_task(hold())
        await asyncio.sleep(.01)
        first.cancel(); second.cancel()
        await asyncio.gather(first, second, return_exceptions=True)
        assert adm.held == {} and adm.waiters == {}
        async with adm.slot(eng, 'task') as info:
            assert info['capacity'] == 2 and info['queue_ms'] >= 0
    run(scenario())


class SlotEngine(BaseHTTPRequestHandler):
    """tqserve-shaped fixture: GET /admin/slots, N slots, FIFO queue beyond them, scripted token stream."""
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_):
        pass

    def reply(self, value, status=200):
        payload = json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers(); self.wfile.write(payload)

    def do_GET(self):
        s = self.server
        if self.path == '/admin/slots' and s.report_slots:
            with s.cond:
                return self.reply({'allocated': s.n, 'slots': s.n, 'busy': s.busy, 'queued': len(s.queue)})
        if self.path == '/slots' and s.report_slots:
            return self.reply([{'id': i} for i in range(s.n)])
        if self.path.endswith('/models'):
            return self.reply({'data': [{'id': 'slot-model'}]})
        self.reply({'error': 'not found'}, 404)

    def do_POST(self):
        s = self.server
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
        user = next((m.get('content', '') for m in reversed(body.get('messages', [])) if m.get('role') == 'user'), '')
        ticket = object()
        arrived = time.perf_counter()
        with s.cond:
            s.queue.append(ticket)
            s.cond.wait_for(lambda: s.busy < s.n and s.queue[0] is ticket)
            s.queue.pop(0); s.busy += 1; s.peak = max(s.peak, s.busy)
            s.log.append({'user': user[:40], 'wait_ms': (time.perf_counter() - arrived) * 1000, 'busy': s.busy})
            s.cond.notify_all()
        try:
            if s.room_barrier and '@all long work' in user:
                s.room_barrier.wait(timeout=20)
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.close_connection = True
            steps = 2 if 'FAST' in user else s.steps
            for i in range(steps):
                time.sleep(s.step_s)
                self.wfile.write(('data: ' + json.dumps({'choices': [{'delta': {'content': f'w{i} '}}]}) + '\n\n').encode()); self.wfile.flush()
            self.wfile.write(('data: ' + json.dumps({'choices': [], 'usage': {'prompt_tokens': 5, 'completion_tokens': steps}}) + '\n\n').encode())
            self.wfile.write(b'data: [DONE]\n\n'); self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            with s.cond:
                s.busy -= 1; s.cond.notify_all()


@pytest.fixture
def slot_engine():
    server = ThreadingHTTPServer(('127.0.0.1', 0), SlotEngine)
    server.n, server.busy, server.peak, server.queue, server.log = 4, 0, 0, [], []
    server.cond = threading.Condition()
    server.room_barrier = None
    server.steps, server.step_s, server.report_slots = 8, .05, True
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    server.url = f'http://127.0.0.1:{server.server_port}/v1'
    yield server
    server.shutdown(); server.server_close(); worker.join(timeout=3)


def test_probe_reads_tqserve_and_llamacpp_slots(slot_engine):
    adm = EngineAdmission(server_ns(_auth=lambda e: {}))
    tq = {'id': 'a', 'kind': 'tqserve', 'base_url': slot_engine.url}
    cpp = {'id': 'b', 'kind': 'llama.cpp', 'base_url': slot_engine.url.removesuffix('/v1'), 'host_gpu': 'other'}
    other = {'id': 'c', 'kind': 'vllm', 'base_url': slot_engine.url, 'host_gpu': 'third'}
    assert run(adm.capacity(tq)) == 4 and run(adm.capacity(cpp)) == 4 and run(adm.capacity(other)) == 1
    slot_engine.report_slots = False
    assert run(EngineAdmission(server_ns(_auth=lambda e: {})).capacity(tq)) == 1


@pytest.fixture
def slot_arena(tmp_path, slot_engine):
    data = tmp_path / 'data'; data.mkdir()
    config = {'engines': [{'id': 'tq', 'name': 'Slot fixture (not a model)', 'kind': 'tqserve', 'base_url': slot_engine.url, 'model': 'slot-model'}],
              'mcp_servers': [], 'web_search': {'provider': 'mock'}, 'ui': {'panes': [], 'tools': []}}
    (data / 'config.json').write_text(json.dumps(config))
    app = Arena(ROOT, data, slot_engine)
    try:
        app.start(); yield app
    finally:
        app.stop()


def room_with(arena, n, engine_id='tq', speakers=None):
    rid = arena.post('/api/rooms', {'settings': {'speakers': speakers or min(n, 4), 'reply_limit': 0}}).json()['id']
    for i in range(n):
        profile = arena.post('/api/profiles', {'engine': engine_id, 'model': 'slot-model', 'name': f'agent{i}-{uuid.uuid4().hex[:6]}', 'params': {}})
        assert profile.status_code == 201, profile.text
        r = arena.post(f'/api/rooms/{rid}/participants', {'slug': f'agent{i}', 'profile_id': profile.json()['id'], 'role': 'worker', 'budget': {'cooldown': 0}})
        assert r.status_code == 200, r.text
    return rid


def wait_idle(arena, rid, limit=20):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        r = arena.get('/api/rooms/' + rid).json()
        if not r['running']:
            return r
        time.sleep(.02)
    raise AssertionError('room never finished')


def set_parallel(arena, value):
    cfg = arena.get('/api/config').json()
    cfg['engines'][0]['parallel'] = value
    assert arena.put('/api/config', cfg).status_code == 200


def test_room_speakers_share_engine_slots(slot_arena, slot_engine):
    rid = room_with(slot_arena, 3)
    set_parallel(slot_arena, 1)
    assert slot_arena.post(f'/api/rooms/{rid}/messages', {'content': '@all go'}).status_code == 202
    wait_idle(slot_arena, rid)
    assert slot_engine.peak == 1
    cfg = slot_arena.get('/api/config').json()
    del cfg['engines'][0]['parallel']
    assert slot_arena.put('/api/config', cfg).status_code == 200
    slot_engine.peak = 0
    assert slot_arena.post(f'/api/rooms/{rid}/messages', {'content': '@all again'}).status_code == 202
    r = wait_idle(slot_arena, rid)
    assert slot_engine.peak == 3, 'probed 4 slots, task work keeps one free'
    assert len(slot_engine.log) == 6
    last = [m for m in r['messages'] if m['author'] != 'human'][-3:]
    assert all(m['metrics']['engine_slots'] == 4 and m['metrics']['queue_ms'] >= 0 for m in last)
    admission = slot_arena.get('/api/admission').json()['engines']
    assert admission[slot_engine.url]['capacity'] == 4 and admission[slot_engine.url]['held'] == 0


def wait_for_first_token(arena, prompt):
    body = {'engine_id': 'tq', 'model': 'slot-model', 'messages': [{'role': 'user', 'content': prompt}], 'params': {}, 'tools': [],
            'session_id': 's-' + uuid.uuid4().hex, 'pane_id': 'p', 'request_id': uuid.uuid4().hex}
    with httpx.stream('POST', arena.url + '/api/chat', json=body, timeout=30) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if line.startswith('data:') and json.loads(line[5:])['type'] in ('first_token', 'content'):
                return
    raise AssertionError('no token')


def test_chat_keeps_its_slot_while_rooms_fill_the_engine(slot_arena, slot_engine):
    slot_engine.room_barrier = threading.Event()
    rooms = [room_with(slot_arena, 3) for _ in range(2)]
    try:
        for rid in rooms:
            assert slot_arena.post(f'/api/rooms/{rid}/messages', {'content': '@all long work'}).status_code == 202
        with slot_engine.cond:
            assert slot_engine.cond.wait_for(lambda: len(slot_engine.log) >= 3, timeout=8)
            assert slot_engine.busy == 3 and not slot_engine.queue
        wait_for_first_token(slot_arena, 'FAST question')
        with slot_engine.cond:
            chat = next(entry for entry in slot_engine.log if 'FAST question' in entry['user'])
            assert chat['busy'] == 4, 'chat reached the engine while the three Room requests were still held'
    finally:
        slot_engine.room_barrier.set()
    for rid in rooms:
        wait_idle(slot_arena, rid, 30)
    assert slot_engine.peak == 4
