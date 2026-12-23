"""WebSocket answer stream (/api/chat/ws): same events as POST /api/chat, no per-site connection cap.

Browsers open at most 6 HTTP/1.1 connections per site, so with 7+ windows the later fetch streams waited for earlier
ones to finish (9-window Arena run, 2026-10-09: 6 answered, then 3). Windows now stream over WebSockets."""
import concurrent.futures as cf
import json
import time
import uuid

import httpx
from websockets.sync.client import connect


def body(prompt, **extra):
    return {'engine_id': 'fixture', 'model': 'fixture-model', 'messages': [{'role': 'user', 'content': prompt}],
            'params': {}, 'tools': [], 'session_id': 'ws-' + uuid.uuid4().hex, 'pane': 0, 'pane_id': 'ws-pane',
            'request_id': uuid.uuid4().hex, **extra}


def ws_url(arena):
    return arena.url.replace('http://', 'ws://') + '/api/chat/ws'


def ws_events(arena, payload, stop_after=None):
    events, buf = [], ''
    with connect(ws_url(arena), open_timeout=10) as ws:
        ws.send(json.dumps(payload))
        for msg in ws:
            if msg.startswith('{"http_error"'):
                return [json.loads(msg)]
            buf += msg
            while '\n\n' in buf:
                packet, buf = buf.split('\n\n', 1)
                data = '\n'.join(l[5:].lstrip() for l in packet.splitlines() if l.startswith('data:'))
                if data and data != '[DONE]':
                    events.append(json.loads(data))
                    if stop_after and events[-1]['type'] == stop_after:
                        return events
    return events


def http_events(arena, payload):
    events = []
    with httpx.stream('POST', arena.url + '/api/chat', json=payload, timeout=20) as r:
        for line in r.iter_lines():
            if line.startswith('data:'):
                events.append(json.loads(line[5:]))
    return events


def text(events):
    return ''.join(e.get('text', '') for e in events if e['type'] == 'content')


def test_ws_stream_matches_http(arena):
    ws = ws_events(arena, body('Hello from the websocket test'))
    http = http_events(arena, body('Hello from the websocket test'))
    assert ws[-1]['type'] == 'done' and http[-1]['type'] == 'done'
    assert text(ws) and text(ws) == text(http)


def test_nine_ws_streams_run_at_once(arena):
    starts, ends = [], []

    def one(i):
        events, buf = [], ''
        with connect(ws_url(arena), open_timeout=10) as ws:
            ws.send(json.dumps(body('SLOW LONG window %d' % i, pane=i, pane_id='ws-%d' % i)))
            for msg in ws:
                buf += msg
                while '\n\n' in buf:
                    packet, buf = buf.split('\n\n', 1)
                    data = '\n'.join(l[5:].lstrip() for l in packet.splitlines() if l.startswith('data:'))
                    if not data or data == '[DONE]':
                        continue
                    e = json.loads(data)
                    if e['type'] == 'start':
                        starts.append(time.monotonic())
                    if e['type'] == 'done':
                        ends.append(time.monotonic())
                        return e
    with cf.ThreadPoolExecutor(9) as ex:
        done = list(ex.map(one, range(9)))
    assert len(done) == 9 and all(d and d['type'] == 'done' for d in done)
    assert max(starts) < min(ends), 'every window starts before the first one finishes'


def test_ws_close_interrupts_run(arena):
    events = ws_events(arena, body('SLOW LONG dropped websocket'), stop_after='content')
    run_id = next(e['run_id'] for e in events if e['type'] == 'start')
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        run = arena.get('/api/runs/' + run_id).json()
        if run['status'] != 'running':
            break
        time.sleep(.03)
    assert run['status'] == 'interrupted' and run['content']


def test_ws_reports_request_errors(arena):
    out = ws_events(arena, {'engine_id': 'fixture', 'messages': [], 'params': {}})
    assert out and out[0]['http_error'] == 422
